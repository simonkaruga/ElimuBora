#!/usr/bin/env bash
# Draw a school's own app icons: a white open book on the school's colour. Needs ImageMagick (convert).
#   scripts/make-icons.sh "#1d4ed8" brands/baraka   a school's own colour, for its own build
# ElimuBora's own icons in assets/ are made from the ElimuBora logo, not drawn here: this script never writes there.
set -euo pipefail
if [ $# -lt 2 ]; then
  echo "usage: scripts/make-icons.sh <colour> <folder>   e.g. \"#1d4ed8\" brands/baraka" >&2
  echo "(assets/ holds ElimuBora's logo icons and is left alone)" >&2
  exit 1
fi
colour="$1"
out="$2"
case "$(cd "$(dirname "$out")" 2>/dev/null && pwd)/$(basename "$out")" in
  "$(cd "$(dirname "$0")/.." && pwd)/assets") echo "refusing to overwrite ElimuBora's logo icons in assets/" >&2; exit 1 ;;
esac
mkdir -p "$out"

# The book, drawn on a 1024 square: two pages with a gap for the spine, and two lines of text on each.
book() {  # $1 scale (1 = full icon), $2 fill
  local s="$1" f="$2"
  printf -- "-fill %s -stroke none " "$f"
  printf -- "-draw \"scale %s,%s translate %s,%s path 'M 502,330 C 420,282 300,270 200,300 L 200,700 C 300,672 420,684 502,732 Z'\" " "$s" "$s" "$3" "$3"
  printf -- "-draw \"scale %s,%s translate %s,%s path 'M 522,330 C 604,282 724,270 824,300 L 824,700 C 724,672 604,684 522,732 Z'\" " "$s" "$s" "$3" "$3"
}
lines() {  # page lines in the background colour
  local s="$1" f="$2"
  printf -- "-stroke %s -strokewidth %s -fill none " "$f" "$(awk "BEGIN{print 18*$s}")"
  for y in 420 500 580; do
    printf -- "-draw \"scale %s,%s translate %s,%s path 'M 270,%s C 340,%s 400,%s 450,%s'\" " "$s" "$s" "$3" "$3" "$y" "$((y-18))" "$((y-14))" "$((y+6))"
    printf -- "-draw \"scale %s,%s translate %s,%s path 'M 574,%s C 624,%s 684,%s 754,%s'\" " "$s" "$s" "$3" "$3" "$((y+6))" "$((y-14))" "$((y-18))" "$y"
  done
}
draw() {  # $1 size, $2 background ("none" for transparent), $3 glyph colour, $4 scale of the glyph, $5 output
  local shift; shift=$(awk "BEGIN{print 512*(1/$4-1)}")  # keep the glyph centred when scaled down
  eval convert -size "$1x$1" "xc:'$2'" -resize 1024x1024 "$(book "$4" "'$3'" "$shift")" \
    "$( [ "$2" = none ] || lines "$4" "'$2'" "$shift")" -resize "$1x$1" "'$5'"
}

draw 1024 "$colour" white 1    "$out/icon.png"                     # iPhone and store listing: no transparency
convert -size 512x512 xc:"$colour" "$out/android-icon-background.png"  # plain colour behind the foreground
draw 512  none      white 0.62 "$out/android-icon-foreground.png"   # inside Android's safe circle
draw 432  none      white 0.62 "$out/android-icon-monochrome.png"   # Android 13 themed icons
draw 1024 none      white 0.5  "$out/splash-icon.png"               # on the coloured splash screen
draw 48   "$colour" white 1    "$out/favicon.png"
echo "icons written to $out"
