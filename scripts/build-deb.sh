#!/bin/sh
# Build the binary .deb into dist/ and check it with lintian.
set -eu
cd "$(dirname "$0")/.."

dpkg-buildpackage -us -uc -b
mkdir -p dist
version=$(dpkg-parsechangelog -S Version)
for f in ../headset-call-bridge_"$version"_*; do
    mv -f "$f" dist/
done
dh_clean

echo
ls -l dist/
if command -v lintian >/dev/null 2>&1; then
    lintian --info dist/headset-call-bridge_"$version"_all.deb || true
fi
