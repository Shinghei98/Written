# Campus worker image review

The [current record](pool-release-verified.json) covers the two installed Linux amd64 manifests. Keep the pilot disabled. The results below apply only to the named digests.

## December 27 event worker update

The [profile update](pool-release-verified.json) replaced only the profile image and dispatcher. The builder checked Linux OCR and ran two simulated jobs in separate child processes without network access. ECR Basic reported zero Critical or High OS package findings on the pushed digest. The sticker source ZIP and destination digest were unchanged. Its earlier scan was read again. Both closed templates matched their renderers. The live dispatcher has no event ID and remains disabled. Keep the combined source ZIP hash separate from the profile ZIP actually submitted to CodeBuild.

## Earlier December 27 closed release

[Release evidence](release-verified.json) ties the earlier digests to the minimal
candidate source. The temporary builder verified the combined ZIP, non-root
containers, offline OCR, sticker checks and exported files. Both immutable
destination images passed fresh ECR Basic scans with zero Critical or High OS
package findings. The three task definitions initially used those images. Both
stacks reported UPDATE_COMPLETE, their worker schedules stayed disabled,
and the temporary build stack reported DELETE_COMPLETE. Old images remain
historical evidence only. Do not redeploy them without a new review.

## December 27 minimal candidates

Both [new candidates](minimal-verified.json) passed CodeBuild. ECR Basic
returned `COMPLETE` with empty finding lists and empty severity maps for
both exact push digests. No results were excluded. The raw maps and explicit
critical and high counts are recorded separately.

| Worker | Digest prefix | Debian package records | Critical | High | Medium | Low |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Profile | `396b81c84787` | 25 | 0 | 0 | 0 | 0 |
| Stickers | `7751f8c6b6ce` | 19 | 0 | 0 | 0 | 0 |

Both final filesystems passed the non-root smoke tests and stopped-container
checks. The profile test exercised the deadline wrapper, stubbed AWS preflight
and English JPEG OCR. The sticker tests exercised the pet and city paths
offline. The OCR dependency graph has ten entries. No model requests or
live pilot jobs were part of this test.

These results cover ECR Basic OS package findings. The checks inventory
Pillow's codecs, the database client's libraries and SQLite's FTS5 marker.
They do not clear all possible vulnerabilities in those components, Python
wheels or statically linked code. A change in source, image digest or scanner
data requires renewed review. No deployment or activation was performed.

## Earlier December 27 security rebuild

The [security rebuild](security-verified.json) passed CodeBuild, including
offline JPEG OCR, both artwork checks and inspection of both stopped containers.
Each ECR basic scan matched the digest from its corresponding push. The
following numbers count package matches across images. A CVE affecting both
images counts twice.

| Image | Critical | High | Medium | Low |
| --- | ---: | ---: | ---: | ---: |
| Prior profile, disabled | 3 | 19 | 41 | 2 |
| Prior stickers, disabled | 2 | 6 | 24 | 0 |
| Previous profile candidate | 3 | 17 | 23 | 2 |
| Previous sticker candidate | 2 | 5 | 6 | 0 |
| Reduced profile candidate | 3 | 5 | 8 | 0 |
| Reduced sticker candidate | 2 | 5 | 6 | 0 |

The reduced profile scan dropped six libxml2, five Expat and one system SASL
high matches. All 21 entries in the OCR dependency graph passed the check.
The sticker image had no OCR stack and its counts stayed the same.

| Earlier reduced candidate matches | Evidence and limits |
| --- | --- |
| Five critical and two high | The two Perl modules and tiffcrop were absent on inspection. The package versions still trigger ECR. The profile image still links libtiff through Leptonica. |
| Eight high | Four util-linux entries per image. The three affected tools are root-only at 0700. There are no setuid or setgid executables. The pilot task definitions specify UID 65534 and drop all capabilities. Removing privileges mitigates the issue without patching util-linux. |
| Fourteen medium | Both images report Perl File::Path, dpkg and util-linux. Profile also reports OpenJPEG and TIFF. Keep these on the vendor update list. Only the build stage handles signed source packages. Profile intake selects the JPEG decoder and does not request JPEG 2000 encoding. |

No finding was suppressed. The basic scan does not establish the safety of
bundled wheels, static code or the previously flagged SQLite build. The
SQLite FTS5 marker remains present. Keep external databases and untrusted
SQL out of the worker. No release was approved. The temporary input,
repositories, build role, project, bucket and build log group were removed.

## Minimal worker runtime

Both recipes build from the same pinned Python amd64 manifest. The
[runtime assembler](worker_root.py) copies only the runtime into a fresh
filesystem, including Debian release information, a status record and file
list per included Debian package, Python wheel metadata and license files.
It omits Perl, util-linux, package managers and shells. The final export
check rejects privileged executables anywhere in the image. Both workers
run as 65534:65534. The database client still carries private LDAP and SASL
libraries. Pillow's private TIFF and OpenJPEG codecs are recorded separately.

The [profile recipe](profile/Dockerfile) builds Leptonica 1.84.1-4 and
Tesseract 5.5.0-1 from a signed Debian snapshot. Leptonica links to JPEG,
PNG and zlib. Its build disables TIFF, JPEG 2000, WebP and GIF. The offline
Tesseract build disables archive, curl, graphics, training and native CPU
optimizations. Both local packages retain the upstream Debian source
versions and license files. Update the pins and rebuild both packages when
Debian publishes security fixes.

The [exporter](../../tools/export_internal_recall.py) and [photo staging](../../tools/prepare_internal_recall.py)
allow only the JPEG decoder for profile inputs. The [tests](../../tools/test_export_internal_recall.py)
cover mislabeled PNGs, malformed data, truncated JPEGs and signed byte preservation.
The [native check](native_inventory.py) walks the OCR executable's linked
dependencies in an exported container. It rejects missing or ambiguous
libraries, a shared Tesseract, archive, curl, LDAP, SASL, XML, Expat, ICU,
TIFF, OpenJPEG and Fontconfig dependencies on that path. It does not analyze dynamic
plugin loading or identify every library compiled into a binary.

## Earlier December 27 registry results

The [December 27 candidate rebuild](rebuild-verified.json) used private,
temporary repositories and a different source digest. Both images passed
the component and permission checks before push. The three root-only
utilities were 0700. The 0644 namesakes in the bash completion directory
are data files. The current [builder](rebuild_images.py) requires the utilities to be absent.
The fresh profile scan reported 3 critical and 17 high matches. The sticker
scan reported 2 critical and 5 high matches. Neither image contained
Module::Load, CPAN::Meta::YAML or tiffcrop. Temporary artifacts were removed
and the release pins are unchanged.

ECR basic scans completed on December 26, 2026. The profile image had 3 critical and 19 high findings. The sticker image had 2 critical and 6 high findings. The scans reported Debian **source** package names. The [Debian tracker](https://security-tracker.debian.org/tracker/) listed all 22 distinct critical and high findings against the corresponding trixie versions as vulnerable at review on December 27. No fixed trixie update was identified for these findings.

On December 27, a [read-only inspection of both release digests](worker-image-review.json) confirmed that both filesystems lacked the components behind all five critical matches and one high match per image. The inspection took 29 seconds. No worker started. CloudFormation confirmed deletion of the temporary project, role and log group. The scan counts remain unchanged.

| ECR source package | Worker | Component to check |
| --- | --- | --- |
| perl 5.40.1-6+deb13u1 | Both | [CVE-2026-151128](https://security-tracker.debian.org/tracker/CVE-2026-151128) and [CVE-2026-151129](https://security-tracker.debian.org/tracker/CVE-2026-151129) affect Module::Load. [CVE-2026-148636](https://security-tracker.debian.org/tracker/CVE-2026-148636) affects CPAN::Meta::YAML. Debian distributes the modules in [perl-modules-5.40](https://packages.debian.org/trixie/all/perl-modules-5.40/filelist) separately from [perl-base](https://packages.debian.org/trixie/amd64/perl-base/filelist). |
| tiff 4.7.0-3+deb13u3 | Profile | [CVE-2026-52490](https://security-tracker.debian.org/tracker/CVE-2026-52490) affects tiffcrop. Debian distributes this tool in [libtiff-tools](https://packages.debian.org/trixie/amd64/libtiff-tools/filelist). Keep the runtime library used by OCR. |

The [component check](worker_components.py) rejects the affected packages and expected files, including copies outside package-managed directories. It requires the expected worker entry point, Python, the dpkg database and the runtime packages. This is a targeted inventory. It cannot identify renamed code or clear other findings in sqlite3, util-linux, expat, libxml2, ICU or cyrus-sasl2. Preserve scanner findings and package metadata. Review outstanding risks before approving a release.

## Current disabled pilot images

The remaining 18 profile and 5 sticker matches were reviewed against the hash-verified release ZIP, the deployed ECS task definitions and a [second inventory](worker-native-review.json). This inspection used GNU readelf on files from stopped containers. It records selected direct library dependencies, file permissions, optional modules and SQLite build markers. A linked library does not establish that a vulnerable function runs.

- Four util-linux alerts per image concern privileged mount or namespace operations. Both released images have setuid mount and umount binaries and executable nsenter. All three ECS task definitions specify UID 65534, drop all capabilities and have no mounted volumes. The application calls none of these utilities. The minimal candidates omit all three.
- Both images link Python SQLite to libsqlite3 with the FTS5 marker present. The [SQLite finding](https://security-tracker.debian.org/tracker/CVE-2026-159452) remains open. The [ontology store](../../semantic/src/written_ontology/v1/store.py) and [music catalogue](../../tools/music_affiliations.py) use local ordinary tables. No FTS5 statements were found. The [profile reader](profile/profile_storage.py) accepts named control files and JPEGs. Keep uploaded databases out of this path.
- Profile OCR links Tesseract to libarchive and then libxml2. The [Python binding](https://security-tracker.debian.org/tracker/CVE-2026-74860) files were absent. Treat the other five libxml2 findings as unresolved. [Photo staging](../../tools/prepare_internal_recall.py) validates JPEG format and the pixel limit before invoking OCR with a local filename. That limits direct XML input. It cannot establish safety across native parsers.
- Fontconfig links to system libexpat. The Python pyexpat extension showed no direct link to system libexpat. Five Expat findings remain unresolved. The [ICU converter](https://security-tracker.debian.org/tracker/CVE-2026-137326) also remains unverified. No direct application charset selection was found.
- Tesseract links through curl and LDAP to SASL. Both images also ship a separate SASL library via psycopg. The [DIGEST-MD5 plugin](https://security-tracker.debian.org/tracker/CVE-2026-107161) filename was absent. This narrows the known exposure but does not exclude embedded implementations.

Keep the current scan counts. Check future vendor updates and retest the native paths after each dependency change. These findings do not approve a release.

## Recheck the released images

From the repository root on a trusted Linux host with GNU readelf and both manifest digests already pulled, render and review this offline script. It creates stopped containers, exports their files without unpacking the tree, and removes the containers. The [native inventory](native_inventory.py) reads individual libraries into temporary files. Neither worker is executed.

```bash
work=$(mktemp -d)
python3.12 -B aws/campus/inspect_images.py --account "$PILOT_ACCOUNT" --local > "$work/check.sh"
bash "$work/check.sh"
```

Without `--local`, [the renderer](inspect_images.py) emits CloudFormation for a temporary pull-only inspection project. Creating the stack and starting a build are separate operations. The build and its logs can incur charges. Use a fresh stack name in us-east-1 and review the change set for one scoped role, one log group and one project. Start the output project once without overrides. Record the two reported package inventories against their digests. Delete the temporary stack and verify removal. A failed or partial inventory leaves the review open.

## Verify a rebuild

Run `python3.12 -B aws/campus/pack_pilot.py --out "$work/context"` with a fresh directory. Verify the combined archive against its separately recorded SHA-256 before extracting it. Follow [the Linux build commands](pack_pilot.py) in the extracted directory. Both recipes now check the installed components offline after the final copy and before non-root OCR or sticker tests. Keep the pinned base, signed Debian snapshots and expiration checks. Refresh both snapshots together when Debian ships fixes or the signed metadata expires.

After an authorized rebuild and publication, compare each exact registry digest with its intended worker, check for a completed fresh ECR scan and review every critical and high finding again. Save the new source and registry digests separately. Never carry a component assessment forward to a different image or turn on dispatch as part of an image review.

For the two minimal digests, save the full ECR Basic `describe-image-scan-findings`
JSON from the trusted pilot account in us-east-1 after authorized publication.
Use the [offline checker](check_worker_scans.py) with the UTC review start time.
It checks the destination repository names, reviewed digests, scan times,
completion, counts and severities. Check the AWS account and region at collection
time. The checker cannot authenticate local JSON or authorize a deployment.

```bash
python3.12 -B aws/campus/check_worker_scans.py --since "$review_started" \
    "$work/profile-scan.json" "$work/stickers-scan.json"
```

### Check the closed release files together

The [offline release check](check_closed_release.py) rebuilds the three source
ZIPs in memory, compares the verification scripts with the reviewed hashes,
and renders both closed stacks from private metadata. It compares each result
with its saved template, checks the pinned image and checks the destination
scans against the same AWS account. Use a directory with `profile.json`,
`stickers.json`, `profile-closed.json` and `stickers-closed.json` and the two
scan filenames above. Keep those files private.

```bash
python3.12 -B aws/campus/check_closed_release.py \
    --deploy out/campus-pilot-build/deploy --since "$review_started" --scans "$work"
```

Omitting both scan arguments runs the source and template checks and reports
each missing scan as null. Any missing or failed check returns nonzero. The
December 27 candidate registry was temporary. Rebuilding may produce different
digests even with identical source ZIPs. Review those images separately before
updating the evidence. A pass covers local files only. Verify live task
definitions, IAM, schedules, idle clusters and monitoring bindings separately.

If an independently reviewed rebuild produced different digests, add
`--reviewed-destination "$work/reviewed-destination.json"`. Include
`sourceZipSHA256` and a `scans` object with exactly `profile` and `stickers`.
Each entry needs `contextZipSHA256` and the approved registry `digest`.
Compare the pushed manifests, stopped-container inventories and build logs
before recording this approval. Keep the review separate from automated
builder output. The checker still verifies the original source archive,
both worker contexts and all verification scripts against
[the pinned baseline](minimal-verified.json). The new digest pair must match
the closed templates and fresh destination ECR results. This local check
cannot authenticate the reviewer or authorize a live update.
