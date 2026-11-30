#!/bin/sh
# Build a signed apt repository (suite "stable", component "main") from a
# directory of .deb files. The output is plain static files for GitHub Pages.
#
# usage: build-apt-repo.sh <deb-dir> <out-dir> <gpg-key-id>
#
# The packages are Architecture: all, so the same Packages index is published
# for every architecture apt may ask for (classic Debian layout, no binary-all).
set -eu

debs=$1
out=$2
key=$3
archs="amd64 arm64 armhf i386"
suite=dists/stable

rm -rf "$out"
mkdir -p "$out/pool/main"
cp "$debs"/*.deb "$out/pool/main/"
cd "$out"

for a in $archs; do
    d=$suite/main/binary-$a
    mkdir -p "$d"
    apt-ftparchive packages pool/main > "$d/Packages"
    gzip -9nk "$d/Packages"
done

apt-ftparchive \
    -o APT::FTPArchive::Release::Origin=headset-call-bridge \
    -o APT::FTPArchive::Release::Label=headset-call-bridge \
    -o APT::FTPArchive::Release::Suite=stable \
    -o APT::FTPArchive::Release::Codename=stable \
    -o APT::FTPArchive::Release::Architectures="$archs" \
    -o APT::FTPArchive::Release::Components=main \
    -o APT::FTPArchive::Release::Description="headset-call-bridge packages" \
    release $suite > $suite/Release

gpg --batch --yes --local-user "$key" --clearsign -o $suite/InRelease $suite/Release
gpg --batch --yes --local-user "$key" --detach-sign --armor -o $suite/Release.gpg $suite/Release
gpg --armor --export "$key" > key.asc

url=${REPO_URL:-https://gfrhd.github.io/headset-call-bridge}
cat > index.html <<EOF
<!doctype html>
<meta charset="utf-8">
<title>headset-call-bridge apt repository</title>
<h1>headset-call-bridge apt repository</h1>
<p>Debian/Ubuntu/Linux Mint:</p>
<pre>
sudo curl -fsSLo /etc/apt/keyrings/headset-call-bridge.asc $url/key.asc
echo "deb [signed-by=/etc/apt/keyrings/headset-call-bridge.asc] $url stable main" | sudo tee /etc/apt/sources.list.d/headset-call-bridge.list
sudo apt update
sudo apt install headset-call-bridge
headset-call-bridge setup
</pre>
<p>Signing key fingerprint: <code>$(gpg --with-colons --fingerprint "$key" | awk -F: '/^fpr/{print $10; exit}')</code></p>
<p>Source: <a href="https://github.com/gfrhd/headset-call-bridge">github.com/gfrhd/headset-call-bridge</a></p>
EOF

echo "apt repository in $out:"
find . -type f | sort
