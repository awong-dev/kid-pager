#!/usr/bin/env bash
# Publish a hardware revision as a GitHub release.
#
#   tools/hw_release.sh <tag> <title> <notes-file> <board-dir>...
#   tools/hw_release.sh hw-v2 "Hardware: carrier v2" notes.md hardware/carrier
#
# The tag must already exist and be pushed. Everything is read from the tag,
# not the working tree. Assets: one zip of the KiCad sources per board dir,
# plus every JLCPCB production zip, BOM and placement file found under it
# (the Fabrication Toolkit's `production/` output). Set DRY_RUN=1 to build the
# assets without creating the release.
set -euo pipefail

if [ $# -lt 4 ]; then
    sed -n '2,10p' "$0"
    exit 2
fi
tag=$1 title=$2 notes=$3
shift 3

root=$(git rev-parse --show-toplevel)
cd "$root"
git rev-parse -q --verify "refs/tags/$tag" >/dev/null || { echo "no such tag: $tag" >&2; exit 1; }

out=$(mktemp -d)
assets=()

for dir in "$@"; do
    dir=${dir%/}
    git cat-file -e "$tag:$dir" 2>/dev/null || { echo "$dir does not exist at $tag" >&2; exit 1; }

    src="$out/$tag-$(basename "$dir")-kicad.zip"
    git archive --format=zip --prefix="$tag/" -o "$src" "$tag" "$dir"
    assets+=("$src")

    found=0
    while IFS= read -r path; do
        case "$path" in
            */production/*.zip)          name="$tag-$(basename "$path" .zip)-jlcpcb.zip" ;;
            */production/bom.csv)        name="$tag-$(basename "$(dirname "$(dirname "$path")")")-bom.csv" ;;
            */production/positions.csv)  name="$tag-$(basename "$(dirname "$(dirname "$path")")")-positions.csv" ;;
            *) continue ;;
        esac
        git show "$tag:$path" > "$out/$name"
        assets+=("$out/$name")
        case "$path" in *.zip) found=1 ;; esac
    done < <(git ls-tree -r --name-only "$tag" -- "$dir")

    [ "$found" = 1 ] || { echo "no production/*.zip under $dir at $tag; run the Fabrication Toolkit and commit its output" >&2; exit 1; }
done

printf '%s\n' "${assets[@]}"
if [ "${DRY_RUN:-0}" = 1 ]; then
    echo "dry run: assets left in $out"
    exit 0
fi

gh release create "$tag" --verify-tag --latest=false --title "$title" --notes-file "$notes" "${assets[@]}"
rm -rf "$out"
