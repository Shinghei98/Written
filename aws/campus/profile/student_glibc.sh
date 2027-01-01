# Included only in the student runtime builder after the signed Trixie setup.
# Debian's glibc 2.44-7 fixes CVE-2026-146837 and CVE-2026-146838. The
# Trixie security archive has no fixed package at the pinned snapshot.
# Isolate the download from all other package selection. The extra gconv
# module package, if required by libc6, stays in the disposable builder.
cat > /tmp/worker.list <<'SOURCES'
deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://snapshot.debian.org/archive/debian/20261230T000000Z/ sid main
SOURCES
apt_worker -o APT::Update::Error-Mode=any update
cat > /tmp/libc-pins <<'PINS'
Package: libc6 libc-bin libc-gconv-modules-extra
Pin: version 2.44-7
Pin-Priority: 990

Package: *
Pin: release n=sid
Pin-Priority: -1
PINS
other_packages() {
    dpkg-query -W -f='${Package} ${Version}\n' | grep -Ev '^(libc6|libc-bin|libc-gconv-modules-extra) '
}
before="$(other_packages)"
apt_worker -o Dir::Etc::Preferences=/tmp/libc-pins -o Dir::Etc::PreferencesParts=- \
    --no-install-recommends --no-remove -y install libc6=2.44-7 libc-bin=2.44-7
test "$before" = "$(other_packages)"
test "$(dpkg-query -W -f='${Version}' libc6)" = 2.44-7
test "$(dpkg-query -W -f='${Version}' libc-bin)" = 2.44-7
test "$(getconf GNU_LIBC_VERSION)" = 'glibc 2.44'
