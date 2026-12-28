#!/usr/bin/env bash
# Usage: scripts/build.sh [--dmg]    (--dmg also writes a macOS disk image to dist/)
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "$project_root"

dmg=0
for argument in "$@"; do
    case "$argument" in
        --dmg) dmg=1 ;;
        *) printf 'Unknown option: %s\n' "$argument" >&2; exit 2 ;;
    esac
done
if [[ "$dmg" == 1 && "$(uname -s)" != "Darwin" ]]; then
    printf '%s\n' '--dmg needs macOS.' >&2
    exit 2
fi

# Homebrew and most Linux distributions refuse pip installs into their own Python, so
# build in the project's .venv unless PYTHON names an interpreter.
if [[ -n "${PYTHON:-}" ]]; then
    build_python="$PYTHON"
else
    build_python="$project_root/.venv/bin/python"
    if [[ ! -x "$build_python" ]]; then
        python3 -m venv "$project_root/.venv"
    fi
fi
"$build_python" -c 'import sys; sys.exit(None if (3, 11) <= sys.version_info < (3, 15) else
    f"FrameSift needs Python 3.11-3.14, found {sys.version.split()[0]}. Set PYTHON to another interpreter.")'

"$build_python" -m pip install '.[raw,heif,build]'
"$build_python" -m PyInstaller --clean --noconfirm framesift.spec

if [[ "$(uname -s)" != "Darwin" ]]; then
    printf '%s\n' 'Build complete. Distribute the entire dist/framesift directory.'
    exit 0
fi

# PyInstaller signs ad hoc. Apple silicon refuses to start an app with a broken signature.
codesign --verify --deep --strict dist/FrameSift.app
printf '%s\n' 'Build complete. Distribute dist/FrameSift.app.'

if [[ "$dmg" == 1 ]]; then
    version="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' dist/FrameSift.app/Contents/Info.plist)"
    image="dist/FrameSift-$version-macos-$(uname -m).dmg"
    staging="$(mktemp -d)"
    trap 'rm -rf -- "$staging"' EXIT
    mkdir "$staging/content"
    ditto dist/FrameSift.app "$staging/content/FrameSift.app"
    cp QUICKSTART.txt "$staging/content/"
    ln -s /Applications "$staging/content/Applications"
    # Do not use "hdiutil makehybrid" here: it adds Finder information to every file, which
    # breaks the app's signature. The previous image is replaced only once this one is good.
    hdiutil create -quiet -volname FrameSift -srcfolder "$staging/content" -format UDZO "$staging/image.dmg"
    mkdir "$staging/mounted"
    hdiutil attach -quiet -nobrowse -readonly -mountpoint "$staging/mounted" "$staging/image.dmg"
    signature=0
    codesign --verify --deep --strict "$staging/mounted/FrameSift.app" || signature=$?
    hdiutil detach -quiet "$staging/mounted"
    if [[ "$signature" != 0 ]]; then
        printf '%s\n' 'The app inside the disk image has a broken signature.' >&2
        exit 1
    fi
    mv -f -- "$staging/image.dmg" "$image"
    printf 'Disk image: %s\n' "$image"
fi
