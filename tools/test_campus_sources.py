"""Keep the student disclosure inventory aligned with the protocol. No network."""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


class CampusSources(unittest.TestCase):
    def test_all_identifiers_accounted_for_once(self):
        client = read("Written/Services/CampusProfile.swift")
        sql = read("aws/campus/profile/admission.sql")
        rows = read("docs/CAMPUS-SOURCES.md").split("## What the source list means")[1]
        groups = {}
        for line in rows.splitlines():
            if line.startswith("| ") and line.count("|") == 4:
                _, title, sources, _, _ = line.split("|")
                groups[title.strip()] = re.findall(r"`([a-z_]+)`", sources)
        listed = [source for items in groups.values() for source in items]
        swift_sources = re.findall(r'"([a-z_]+)"', client.split('static let supported: Set<String> = [')[1].split(']')[0])
        sql_sources = re.findall(r"'([a-z_]+)'", sql.split("allowed_sources <@ array[")[1].split("]")[0])
        self.assertGreater(len(listed), 0)
        self.assertCountEqual(listed, swift_sources)
        self.assertCountEqual(listed, sql_sources)
        excluded = re.search(r'selected\.isDisjoint\(with: \[([^\]]+)\]', client)
        self.assertIsNotNone(excluded)
        self.assertCountEqual(groups["Excluded from student analysis"], re.findall(r'"([a-z_]+)"', excluded[1]))

    def test_analysis_policy_and_photo_limits(self):
        doc = read("docs/CAMPUS-SOURCES.md")
        policy = re.search(r'static let policy = "([^"]+)"', read("Written/Services/CampusProfile.swift"))[1]
        sql = read("aws/campus/profile/admission.sql")
        self.assertIn(f"policy='{policy}'", sql)
        self.assertIn(f"`{policy}`", doc)
        self.assertIn("interval '2 hours'", sql)
        self.assertIn("up to two hours", doc)
        limits = read("Written/Services/CampusEnrollment.swift").split("struct CampusPhotos {")[1]
        count, size = (int(re.search(rf"static let {key} = ([0-9_]+)", limits)[1])
                       for key in ("limit", "jpegLimit"))
        self.assertIn(f"up to {count} still images per selection", doc)
        self.assertIn(f"up to {size / 1_000_000:g} MB each", doc)

    def test_invitation_required_at_connection_and_retry(self):
        model = read("Written/ViewModels/DistillViewModel.swift")
        sync = read("Written/Services/SyncService.swift")
        raw = read("Written/Services/RawArchive.swift")
        for source, function, action in (
            (model, "distill(source:", "dispatchDistill(source:"),
            (sync, "importRoot(owner:", "ImportStorage.root(owner:"),
            (raw, "flushReplayArchives()", "await upload("),
        ):
            with self.subTest(function=function):
                body = source.split("func " + function, 1)[1].split("\n    }", 1)[0]
                check = body.index("try await CampusEnrollment.requireActiveRoute(owner: owner)")
                self.assertIn("#if WRITTEN_CAMPUS_STUDENT", body[:check])
                self.assertLess(check, body.index(action))

    def test_optional_questions_follow_an_enrolled_connection_and_its_upload(self):
        model = read("Written/ViewModels/DistillViewModel.swift")
        connect = model.split("func distill(source:", 1)[1].split("\n    }", 1)[0]
        self.assertEqual(model.count("campusAnchors.connect("), 2)
        photos = model.split("func connectCampusPhotos(", 1)[1].split("\n    }", 1)[0]
        prompt = photos.index('campusAnchors.connect("photos", owner: owner, selection: nonce')
        self.assertIn("try await CampusEnrollment.requireActiveRoute(owner: owner)", photos[:prompt])
        self.assertIn("try await PhotosDistiller.inventory(selection: selection)", photos[:prompt])
        self.assertIn("#if WRITTEN_CAMPUS_ANCHORS", photos[:prompt])
        self.assertIn("guard let nonce = LibraryPhotoUploader.startAfterImport(", photos[:prompt])
        self.assertIn("inventoryRecord(count: images.count, sample: nonce)", photos[prompt:])
        start = connect.index("dispatchDistill(source:")
        self.assertLess(connect.index("try await CampusEnrollment.requireActiveRoute("), start)
        self.assertIn("#if WRITTEN_CAMPUS_ANCHORS", connect[start:connect.index("campusAnchors.connect(")])
        self.assertIn("if status(for: source).isRunning { campusAnchors.connect(source, owner: owner)", connect)
        finish = model.split("func finishSummary(", 1)[1].split("\n    }", 1)[0]
        receive = finish.index("campusAnchors.finished(ticket, owner: owner, source: source, saved: saved)")
        self.assertIn("AccountScope.current == owner", finish[:receive])
        self.assertIn("profileImports.finishUpload(ticket, source: source)", finish[:receive])

    def test_timed_review_is_independent_of_optional_image_uploads(self):
        sheet = read("Written/Views/CampusPhotoSheet.swift")
        self.assertIn("@State private var uploadForProfile = false", sheet)
        self.assertIn("isOn: $uploadForProfile", sheet)
        self.assertIn("uploadForProfile ? draw.selection.withUploads() : draw.selection", sheet)
        self.assertIn("30 seconds", sheet)
        self.assertNotIn("CampusPhotoPass.limit", sheet)
        self.assertNotIn("request_campus_photo_anchors", sheet)
        draw = sheet.split("static func randomDraw()", 1)[1].split("\n    }", 1)[0]
        self.assertIn("PhotosDistiller.visibleOptions()", draw)
        self.assertIn("permission == .authorized || permission == .limited", draw)
        self.assertIn("if !asset.isHidden", draw)
        for text in ("creationDate", "sortDescriptors", "fetchLimit", "prefix(", "startAfterImport", "connectCampusPhotos"):
            self.assertNotIn(text, draw)
        upload = read("Written/Services/LibraryPhotoUploader.swift")
        self.assertNotIn(".shuffled(", upload)
        self.assertNotIn("CampusPhotoPass.limit", upload)
        distiller = read("Written/Services/PhotosDistiller.swift")
        self.assertIn("CampusPhotoPass.collect(", distiller)
        self.assertNotIn("CampusPhotoPass.limit", distiller)

    def test_student_build_excludes_legacy_data_and_publication(self):
        model = read("Written/ViewModels/DistillViewModel.swift")
        sync = read("Written/Services/SyncService.swift")
        raw = read("Written/Services/RawArchive.swift")
        for source, name in ((model, "distillHealth"), (model, "publishDiscoveryCard"),
                             (model, "retryPendingHealthReplay"), (sync, "flushHealthReplay")):
            with self.subTest(name=name):
                body = source.split("func " + name + "(", 1)[1].split("\n    }", 1)[0]
                self.assertTrue(body.split("{", 1)[1].strip().startswith("#if !WRITTEN_CAMPUS_STUDENT"))
                self.assertTrue(body.strip().endswith("#endif"))
        self.assertEqual(sync.count('guard source != "health", source != "location"'), 2)
        self.assertIn('source != "health", source != "location"', model)
        export = raw.split("private func permittedReplaySource", 1)[1].split("return source", 1)[0]
        self.assertIn("#if WRITTEN_CAMPUS_STUDENT", export)
        self.assertIn("return nil", export)

    def test_release_binary_checks_the_text_entry_and_location_row(self):
        from tools import student_archive
        self.assertIn(b"campus.continuePersonality", student_archive.REQUIRED)
        self.assertIn(b"Set your location", student_archive.FORBIDDEN)
        grow = read("Written/Views/GrowProfileView.swift")
        self.assertIn('accessibilityIdentifier("campus.continuePersonality")', grow)
        self.assertIn('"Continue with text only"', grow)

    def test_private_corrections_are_in_memories_before_or_after_personality(self):
        grow = read("Written/Views/GrowProfileView.swift")
        memories = read("Written/Views/DashboardView.swift")
        card = read("Written/Views/CampusCorrections.swift")
        disclosure = read("Written/Services/CampusAnchors.swift")
        self.assertNotIn("CampusCorrections", grow)
        self.assertIn("Memories → Corrections", disclosure)
        self.assertNotIn("Grow → Corrections", disclosure)
        # A rejection after an app connection must be accessible without
        # a completed profile, with the owner and visibility gates intact.
        panel = memories.split("ClaimReviewView(owner:", 1)[1].split("#endif", 1)[1].split("photosSection", 1)[0]
        self.assertIn("#if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS", panel)
        self.assertIn("if let owner = memoryOwner, isVisible, scenePhase != .background", panel)
        self.assertIn("CampusCorrectionsCard(owner: owner)", panel)
        self.assertIn(".id(owner)", panel)
        self.assertNotIn("personality", panel)
        owner = memories.split("var memoryOwner:", 1)[1].split("\n    }", 1)[0]
        for check in ("auth.userID", "owner == AccountScope.current", "!viewModel.isDisconnectingAll"):
            self.assertIn(check, owner)
        self.assertIn('MemoryDisclosureButton(title: "Corrections"', card)
        self.assertIn(".memoryCard()", card)
        self.assertIn(".privacySensitive()", card)
        self.assertIn('accessibilityIdentifier("campus.corrections")', card)
        self.assertNotIn(".sheet(", card)
        self.assertIn(".task(id: revision)", card.split("if expanded {", 1)[1].split(".memoryCard()", 1)[0])
        self.assertIn("guard current, expanded, request == revision, !Task.isCancelled", card)
        self.assertIn("items?.contains(item) == true", card)
        self.assertIn("CampusCorrection.list(owner: owner)", card)

    def test_student_profile_actions_live_in_one_personality_row(self):
        grow = read("Written/Views/GrowProfileView.swift")
        header = grow.split("private func promptHeader(", 1)[1].split("private var prompts:", 1)[0]
        self.assertIn("#if WRITTEN_CAMPUS_PROFILE && !WRITTEN_CAMPUS_STUDENT", header)
        self.assertIn("if let scope = pendingPersonality", grow)
        self.assertIn("if pendingPersonality != nil { return rows.filter { $0 != .personality } }", grow)
        control = read("Written/Views/CampusProfileControl.swift")
        student = control.split("private var content: some View {", 1)[1].split("#else", 1)[0]
        self.assertIn("ConnectedBar(modality: .personality", student)
        self.assertIn("personalityExpanded(scope, preference: disclosure)", student)
        self.assertIn("if expanded {", student)
        self.assertNotIn("Private profile", student)
        self.assertNotIn("Cloud analysis isn’t available for this account or import", control)
        for action in ("refreshCampusProfile(scope)", "approveCampusProfile(scope)", "stopCampusProfile(scope)"):
            self.assertIn(action, control)

    def test_student_saving_and_cloud_review_remain_separate(self):
        view = read("Written/Views/CampusProfileControl.swift")
        grow = read("Written/Views/GrowProfileView.swift")
        reply = read("Written/Views/ChatGPTImportSheet.swift")
        photos = read("Written/Views/CampusPhotoSheet.swift")
        approval, picker = view.split("struct CampusConnectionPicker:", 1)
        self.assertIn("CampusConnectionPicker(modality:", grow)
        self.assertIn("campusPickerOwner = AccountScope.current", grow)
        start = grow.split("private func startChosenSource() {", 1)[1].split("\n    }", 1)[0]
        self.assertLess(start.index("guard owner == AccountScope.current"), start.index("viewModel.distill("))
        self.assertIn("self.review = nil", picker)
        self.assertIn("review = CampusConnectionReview(source: source, owner: owner)", picker)
        self.assertIn("approveCampusProfile(scope)", approval)
        self.assertIn("stopCampusProfile(scope)", approval)
        self.assertIn("CampusConnectionReview.details[source]", approval)
        self.assertIn("ForEach(scope.sources,", approval)
        self.assertIn("scope.supported && progress == .server(.absent)", approval)
        self.assertIn('.onChange(of: scope) { _ in reviewing = false }', approval)
        self.assertIn('Button("Not now") { reviewing = false }', approval)
        self.assertLess(picker.index("Text(review.records)"), picker.index('Button("Connect and save")'))
        self.assertLess(picker.index("review.canConnect("), picker.index("onChoose(review.source)"))
        self.assertLess(photos.index("map and location services"), photos.index("connectCampusPhotos("))
        for text, action in [(picker, 'Button("Connect and save")'), (photos, "connectCampusPhotos("),
                             (reply, "pasteButton")]:
            with self.subTest(action=action):
                before_save = text.split(action, 1)[0]
                for term in ["Supabase", "United States", "separately", "Disconnect all"]:
                    self.assertIn(term, before_save)
                self.assertNotIn("approveCampusProfile(", text)

    def test_no_automatic_new_connections_for_students(self):
        shell = read("Written/Views/AppShell.swift")
        for name in ("refreshDuolingoIfDue", "refreshStreamingIfDue", "importSafariIfDelivered"):
            with self.subTest(name=name):
                for call in re.finditer(r"viewModel\." + name + r"\(", shell):
                    prefix = shell[:call.start()].split("#if !WRITTEN_CAMPUS_STUDENT")[-1]
                    self.assertNotIn("#endif", prefix)
                    self.assertNotIn("#else", prefix)
        self.assertIn("LibraryPhotoUploader.resumeIfOwed()", shell)

    def test_local_references(self):
        for path in re.findall(r'\]\(([^)]+)\)', read("docs/CAMPUS-SOURCES.md")):
            if not path.startswith(("https://", "mailto:")):
                self.assertTrue((ROOT / "docs" / path).is_file(), path)


if __name__ == "__main__":
    unittest.main()
