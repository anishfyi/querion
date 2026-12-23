#!/bin/sh
# Installs Querion on macOS or Linux:
#
#   curl -fsSL https://querion.velofy.co/install.sh | sh
#
# It uses uv (https://docs.astral.sh/uv/) and installs uv first when it is missing.
# It never needs sudo and changes nothing outside your home folder. Run it again to update.
#
# Options, set before `sh`:
#   QUERION_EXTRAS=slack,mysql            which optional parts to install (chat,databases when not set)
#   QUERION_VERSION=1.0.0                 a certain version
#   QUERION_PACKAGE=./querion-1.0.0-py3-none-any.whl    a file instead of the published package
#   QUERION_NO_SETUP=1                    don't offer `querion setup` afterwards

set -eu

REPO=anishfyi/querion
EXTRAS=${QUERION_EXTRAS-chat,databases}
VERSION=${QUERION_VERSION-}

# Everything is in functions, so that a download that breaks off runs nothing.

say() { printf '%s\n' "$*"; }
fail() { printf '\n%s\n' "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

# Reads a page, or writes a file with a second argument. https only, also after a redirect.
get() {
    if has curl; then
        curl -fsSL --proto '=https' --proto-redir '=https' --retry 2 "$1" ${2:+-o "$2"}
    elif has wget; then
        if wget --help 2>&1 | grep -q https-only; then set -- "$1" "${2:--}" --https-only; else set -- "$1" "${2:--}"; fi
        wget -q ${3+"$3"} -O "$2" "$1"
    else
        fail "This needs curl or wget, and neither is here. Install one of them and try again."
    fi
}

# Asks at the terminal, also when this script itself comes through a pipe. Without a terminal the answer is no.
yes_to() {
    [ -t 1 ] && { : </dev/tty; } 2>/dev/null || return 1
    printf '%s [Y/n] ' "$1"
    read -r answer </dev/tty || return 1
    case $answer in '' | [Yy]*) return 0 ;; *) return 1 ;; esac
}

check_computer() {
    case $(uname -s) in
        Darwin | Linux) ;;
        *) fail "Querion runs on macOS and Linux. On Windows, use WSL: https://learn.microsoft.com/windows/wsl/install" ;;
    esac
    case $(uname -m) in
        x86_64 | amd64 | arm64 | aarch64) ;;
        *) fail "Querion runs on 64-bit Intel, AMD and Arm processors. This one is $(uname -m)." ;;
    esac
    [ -n "${HOME-}" ] && [ -d "$HOME" ] || fail "There is no home folder (HOME). Querion is installed into one."
    if [ "$(id -u)" = 0 ] && [ -z "${QUERION_IMAGE-}" ]; then
        say "You are root. Querion will work, and it is safer with a user of its own: https://querion.velofy.co/docs/server/"
    fi
}

find_uv() {
    PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    export PATH
    has uv && return
    say "Querion needs uv, a small program that installs Python tools. I'm installing it now, from https://astral.sh/uv, into ~/.local/bin."
    script=$(mktemp)
    get https://astral.sh/uv/install.sh "$script" || fail "I couldn't download uv. Check the internet connection and try again."
    UV_NO_MODIFY_PATH=1 sh "$script" -q || fail "uv didn't install. See https://docs.astral.sh/uv/getting-started/installation/"
    rm -f "$script"
    has uv || fail "uv is installed, and I can't find it. Open a new terminal and run this again."
}

# What an earlier installation has beside the usual parts, so that an update drops nothing.
# uv keeps one requirement on each line of its receipt.
keep_parts() {
    receipt=$(uv tool dir)/querion/uv-receipt.toml
    [ -f "$receipt" ] || return 0
    had=$(sed -n '/name = "querion"/s/.*name = "querion"[^}]*extras = \[\([^]]*\)\].*/\1/p' "$receipt" | tr -d '" ' | head -n 1)
    if [ -z "${QUERION_EXTRAS-}" ] && [ -n "$had" ]; then EXTRAS=$EXTRAS,$had; fi
    OTHERS=$(sed -n '/name = "querion"/!s/^ *{ name = "\([^"]*\)", extras = \[\([^]]*\)\].*/\1[\2]/p; /name = "querion"/!s/^ *{ name = "\([^"]*\)" }.*/\1/p' \
        "$receipt" | tr -d '" ')
}

# The package with its optional parts, by its name or from a file.
named() {
    if [ -n "$EXTRAS" ]; then printf 'querion[%s]' "$EXTRAS"; else printf querion; fi
}

from_file() {
    folder=$(cd "$(dirname "$1")" && pwd)
    printf '%s @ file://%s/%s' "$(named)" "$folder" "$(basename "$1")"
}

try_install() {
    set -- "$1"
    for other in $OTHERS; do set -- "$@" --with "$other"; done
    uv tool install --python '>=3.11,<3.15' --upgrade "$@" >"$LOG" 2>&1
}

install_querion() {
    OTHERS=
    LOG=$(mktemp)
    trap 'rm -f "$LOG"' EXIT
    keep_parts
    if [ -n "${QUERION_PACKAGE-}" ]; then
        [ -f "$QUERION_PACKAGE" ] || fail "There is no file at $QUERION_PACKAGE."
        say "Installing Querion from $QUERION_PACKAGE"
        try_install "$(from_file "$QUERION_PACKAGE")" || broken
        return
    fi
    say "Installing Querion. This takes a minute."
    if [ -n "$VERSION" ]; then wanted="==$VERSION"; else wanted=">=1.0"; fi
    try_install "$(named)$wanted" && return
    say "The Python package index doesn't have it, so I'm taking it from GitHub."
    from_github
}

# The wheel of a release, checked against the checksums that the release carries. It stays in
# ~/.querion/packages, because uv goes back to it when a part is added later.
from_github() {
    if [ -n "$VERSION" ]; then which="tags/v$VERSION"; else which=latest; fi
    release=$(get "https://api.github.com/repos/$REPO/releases/$which") || broken
    wheel=$(printf '%s' "$release" | tr ',' '\n' |
        sed -n "s|.*\"browser_download_url\": *\"\(https://github.com/$REPO/releases/download/[^\"]*/querion-[^\"/]*-py3-none-any\.whl\)\".*|\1|p" | head -n 1)
    [ -n "$wheel" ] || fail "The newest release has no package to install. See https://github.com/$REPO/releases"
    file=$(basename "$wheel")
    packages=$HOME/.querion/packages
    (umask 077 && mkdir -p "$packages")
    new=$(mktemp -d "$packages/new.XXXXXX")
    if ! { get "$wheel" "$new/$file" && get "${wheel%/*}/SHA256SUMS" "$new/SHA256SUMS"; }; then
        rm -rf "$new"
        fail "I couldn't download $file with its checksum from GitHub. Try again later."
    fi
    if ! (cd "$new" && matches "$file"); then
        rm -rf "$new"
        fail "The download doesn't match its checksum, so I deleted it. Try again later."
    fi
    mv -f "$new/$file" "$packages/$file"
    rm -rf "$new"
    try_install "$(from_file "$packages/$file")" || broken
    for old in "$packages"/querion-*.whl; do
        [ "$old" = "$packages/$file" ] || rm -f "$old"
    done
}

matches() {
    wanted=$(sed -n "s/^\([0-9a-f]\{64\}\)  *\*\{0,1\}$1\$/\1/p" SHA256SUMS | head -n 1)
    if has sha256sum; then found=$(sha256sum "$1"); else found=$(shasum -a 256 "$1"); fi
    [ -n "$wanted" ] && [ "$wanted" = "${found%% *}" ]
}

broken() {
    [ -s "$LOG" ] && tail -n 15 "$LOG" >&2
    fail "Querion didn't install. The lines above say why. For help: https://github.com/$REPO/issues"
}

finish() {
    bin=$(uv tool dir --bin)
    [ -x "$bin/querion" ] || fail "Querion is installed, and its command isn't in $bin. Run: uv tool update-shell"
    say
    say "$("$bin/querion" version 2>/dev/null || echo querion) is installed."
    case ":$OLD_PATH:" in
        *":$bin:"*) run=querion ;;
        *)
            run=$bin/querion
            if yes_to "Your terminal doesn't look in $bin yet. Add it to your shell's settings?"; then
                uv tool update-shell >/dev/null 2>&1 && say "Done. New terminals will find it." || true
            else
                say "To use the short command, add $bin to your PATH, or run: uv tool update-shell"
            fi
            ;;
    esac
    if [ -z "${QUERION_NO_SETUP-}" ] && yes_to "Set Querion up now?"; then
        rm -f "$LOG"
        exec "$bin/querion" setup </dev/tty
    fi
    say
    say "Set it up:                         $run setup"
    say "Or try it with a made-up company:  $run demo"
}

main() {
    OLD_PATH=${PATH-}
    check_computer
    find_uv
    install_querion
    finish
}

main
