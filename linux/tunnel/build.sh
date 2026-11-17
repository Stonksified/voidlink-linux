#!/bin/sh
# Build the tunnel as a static iOS arm64 archive for VoidLink: build.sh <out.a> <clang> <sdk>
set -e
OUT=$(realpath -m "$1"); CLANG=$2; SDK=$3
cd "$(dirname "$0")"
export GOOS=ios GOARCH=arm64 CGO_ENABLED=1
export CC="$CLANG -target arm64-apple-ios17.0 -isysroot $SDK"
export CGO_CFLAGS="-O2 -g0"
export CGO_LDFLAGS="-target arm64-apple-ios17.0 -isysroot $SDK"
# ts_omit_*: features VoidLink doesn't use (smaller binary).
TAGS=ts_omit_aws,ts_omit_bird,ts_omit_tap,ts_omit_kube,ts_omit_completion,ts_omit_ssh,ts_omit_wakeonlan,ts_omit_capture,ts_omit_relayserver,ts_omit_taildrop,ts_omit_tpm,ts_omit_syspolicy,ts_omit_webclient,ts_omit_drive
go build -buildmode=c-archive -trimpath -tags "$TAGS" -ldflags="-s -w" -o "$OUT" .
rm -f "${OUT%.a}.h"
