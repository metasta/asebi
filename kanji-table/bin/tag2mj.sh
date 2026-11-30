#!/bin/sh -
# usage: tag2mj.sh ipamjm.ttf

ipamjm="$1"
test -r "$ipamjm" || { echo "$ipamjm not found" >&2; exit 1; }

python3 -c 'from fontTools.ttLib import TTFont; import sys; f = TTFont(sys.argv[1]); [print(f"{gid}\t{name}") for gid, name in enumerate(f.getGlyphOrder())]' "$ipamjm" \
	| LC_ALL=C sort
