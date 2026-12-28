#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
echo 'AI Scout  http://127.0.0.1:8000/web/'
exec python3 -m http.server 8000 --bind 127.0.0.1
