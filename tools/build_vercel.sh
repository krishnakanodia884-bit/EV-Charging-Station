#!/usr/bin/env sh
set -eu

mkdir -p public/docs
sed "s|__BACKEND_URL__|${BACKEND_URL:-}|g" frontend/index.html > public/index.html
cp snapshot/offline_snapshot.js public/offline_snapshot.js
cp snapshot/offline_snapshot.json public/offline_snapshot.json
cp docs/METHODOLOGY.md public/docs/methodology.md
