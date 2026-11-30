#!/usr/bin/env python3
"""Normalize an order-preserving IPAmj CFF from its source design space.

The legacy build used ``IS -cff -z2`` between ``tx`` and ``mergeFonts``.
``IS`` used proprietary rasterizer-based intelligent scaling, so it cannot be
reproduced exactly.  Asebi's compatibility policy is deliberately simpler and
fully deterministic:

* read the source UPM from the original TrueType font;
* scale every design coordinate to 1000 UPM with
  ``floor(value * 1000 / source_upm + 0.5)``;
* do not translate glyphs or apply glyph-specific corrections; and
* emit a 1000-UPM CFF FontMatrix (0.001).

The raw CFF is intentionally addressed by glyph index, not its generated
names.  Current ``tx +b`` keeps its glyph *order* for IPAmj but cannot retain
the invalid ``post`` names.  This tool restores the original TTF glyph names
at the same indexes structurally, including every ``mjNNNNNN`` name consumed
by the current symbolic glyph importer.
"""

from __future__ import annotations

import argparse
import copy
import io
import math
import os
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable

from fontTools.cffLib import CFFFontSet
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.ttLib import TTFont


DESTINATION_UPM = 1000

# CFF dictionary values expressed in font units.  BlueScale and
# ExpansionFactor are ratios and must remain unchanged.
PRIVATE_DIMENSION_FIELDS = (
    "BlueValues",
    "OtherBlues",
    "FamilyBlues",
    "FamilyOtherBlues",
    "StdHW",
    "StdVW",
    "StemSnapH",
    "StemSnapV",
    "BlueShift",
    "BlueFuzz",
    "ForceBoldThreshold",
    "defaultWidthX",
    "nominalWidthX",
)
TOP_DIMENSION_FIELDS = ("FontBBox", "UnderlinePosition", "UnderlineThickness")


def as_fraction(value: Any) -> Fraction:
    """Turn a CFF number into an exact rational without binary-float ties."""

    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value, 1)
    if isinstance(value, float):
        # CFF source coordinates produced by tx are integral for IPAmj.  This
        # still makes an unusual decimal operand deterministic if encountered.
        return Fraction(str(value))
    return Fraction(value)


def scale_value(value: Any, source_upm: int, destination_upm: int) -> int:
    """Return floor(value * destination/source + 0.5), including negatives.

    Python's // is mathematical floor, so this implements the adopted
    round-half-towards-positive-infinity policy exactly.  In particular it is
    intentionally not Python's bankers' round and not round-half-away-from-0.
    """

    scaled = as_fraction(value) * destination_upm / source_upm
    return (scaled.numerator * 2 + scaled.denominator) // (2 * scaled.denominator)


def scale_cff_value(value: Any, source_upm: int, destination_upm: int) -> Any:
    if isinstance(value, (list, tuple)):
        return [scale_value(item, source_upm, destination_upm) for item in value]
    return scale_value(value, source_upm, destination_upm)


def read_cff(path: Path) -> CFFFontSet:
    cff = CFFFontSet()
    # cffLib resolves CharStrings lazily, so the backing stream must outlive
    # decompilation.  Keeping a BytesIO owned by this call avoids retaining an
    # open repository file and remains practical for this ~27 MiB source CFF.
    cff.decompile(io.BytesIO(path.read_bytes()), None)
    if len(cff.fontNames) != 1:
        raise ValueError(f"{path}: expected one CFF font, found {len(cff.fontNames)}")
    return cff


def write_cff(cff: CFFFontSet, path: Path) -> None:
    # A naked CFF does not have an SFNT head timestamp.  Supplying a minimal
    # TTFont gives cffLib the compiler context it expects without recalculating
    # bboxes behind this tool's explicit scaling policy.
    font = TTFont(recalcBBoxes=False, recalcTimestamp=False)
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("wb") as stream:
        cff.compile(stream, font)
    os.replace(temporary, path)


def write_geometry_sidecar(cff_path: Path, sidecar_path: Path) -> int:
    """Write the legacy-compatible normalized outline top for every CFF GID.

    The v1.011 ``tag2gname-lsb-tsb.sh`` obtained this quantity from ``tx
    -mtx`` after IPAmj had been normalized. Its required integer upper bound
    is the ceiling of the *geometric* (not control-point) y maximum. BoundsPen
    follows cubic extrema, and this explicit ceiling reproduces historical
    vmtx values, including glyphs with fractional extrema.

    Reading the just-written CFF is intentional: the sidecar describes the
    serialized normalized CFF consumed by later build stages, rather than the
    original TrueType outlines or an in-memory intermediate.
    """

    cff = read_cff(cff_path)
    top = cff[cff.fontNames[0]]
    charset = list(top.charset)
    if not charset or charset[0] != ".notdef":
        raise ValueError(f"{cff_path}: CFF GID 0 is not .notdef")
    if len(set(charset)) != len(charset):
        raise ValueError(f"{cff_path}: duplicate glyph names")

    temporary = sidecar_path.with_name(f".{sidecar_path.name}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as output:
        output.write("# source_gid\tglyph_name\tbbox_top\n")
        output.write("# bbox_top = ceil(geometric normalized-CFF yMax); empty glyphs use 0\n")
        for source_gid, glyph_name in enumerate(charset):
            pen = BoundsPen(None)
            top.CharStrings[glyph_name].draw(pen)
            if pen.bounds is None:
                bbox_top = 0
            else:
                y_max = pen.bounds[3]
                if not math.isfinite(y_max):
                    raise ValueError(f"GID {source_gid} {glyph_name}: non-finite yMax")
                bbox_top = math.ceil(y_max)
            output.write(f"{source_gid}\t{glyph_name}\t{bbox_top}\n")
    os.replace(temporary, sidecar_path)
    return len(charset)


def recording_and_width(charstring: Any) -> tuple[list[tuple[str, tuple]], Any]:
    pen = RecordingPen()
    charstring.draw(pen)
    return pen.value, charstring.width


def scaled_recording(
    recording: Iterable[tuple[str, tuple]], source_upm: int, destination_upm: int
) -> list[tuple[str, tuple]]:
    result: list[tuple[str, tuple]] = []
    for operator, points in recording:
        if operator == "addComponent":
            raise ValueError("CFF charstrings cannot contain composite glyph operations")
        scaled_points = tuple(
            tuple(scale_value(value, source_upm, destination_upm) for value in point)
            for point in points
        )
        result.append((operator, scaled_points))
    return result


def charstring_from_recording(
    recording: Iterable[tuple[str, tuple]], width: int, private: Any, global_subrs: Any
) -> Any:
    # T2CharStringPen writes the supplied number literally.  Type 2 encodes an
    # explicit width as ``actualWidth - nominalWidthX`` and omits it when it is
    # the defaultWidthX, so perform that encoding here rather than allowing the
    # 1000-UPM Private DICT to be interpreted as if it were source-space data.
    default_width = int(getattr(private, "defaultWidthX", 0))
    nominal_width = int(getattr(private, "nominalWidthX", 0))
    encoded_width = None if width == default_width else width - nominal_width
    pen = T2CharStringPen(encoded_width, glyphSet=None, roundTolerance=0.0, CFF2=False)
    for operator, points in recording:
        method = getattr(pen, operator)
        method(*points)
    # Preserve the source path operation sequence at this stage.  The next,
    # explicit tx +S step is the only stage allowed to optimize/subroutinize
    # charstrings; keeping normalization non-optimizing also makes historical
    # coordinate regression comparisons direct.
    return pen.getCharString(private=private, globalSubrs=global_subrs, optimize=False)


def transform_private_dict(private: Any, source_upm: int, destination_upm: int) -> list[str]:
    """Scale present coordinate-valued private-dictionary entries in place."""

    transformed: list[str] = []
    if private is None:
        return transformed
    for field in PRIVATE_DIMENSION_FIELDS:
        if field in private.rawDict:
            value = private.rawDict[field]
            setattr(private, field, scale_cff_value(value, source_upm, destination_upm))
            transformed.append(field)
    return transformed


def make_scaled_private_dicts(
    top: Any, source_upm: int, destination_upm: int
) -> tuple[dict[int, Any], list[tuple[Any, Any]], set[str]]:
    """Make scaled private dictionaries while raw charstrings retain theirs.

    A Type 2 charstring needs its original default/nominal widths when it is
    decompiled.  Deep-copying the dictionaries lets us read each raw glyph and
    construct the normalized glyph in a single pass, without ever decoding a
    source width using the destination dictionary.
    """

    transformed: set[str] = set()
    replacements: dict[int, Any] = {}
    assignments: list[tuple[Any, Any]] = []
    if getattr(top, "Private", None) is not None:
        scaled = copy.deepcopy(top.Private)
        transformed.update(transform_private_dict(scaled, source_upm, destination_upm))
        replacements[id(top.Private)] = scaled
        assignments.append((top, scaled))
    for fd in getattr(top, "FDArray", []) or []:
        if getattr(fd, "Private", None) is not None:
            scaled = copy.deepcopy(fd.Private)
            transformed.update(transform_private_dict(scaled, source_upm, destination_upm))
            replacements[id(fd.Private)] = scaled
            assignments.append((fd, scaled))
    return replacements, assignments, transformed


def normalize(args: argparse.Namespace) -> dict[str, Any]:
    input_ttf = TTFont(args.ttf, lazy=True)
    source_order = input_ttf.getGlyphOrder()
    source_upm = int(input_ttf["head"].unitsPerEm)
    input_ttf.close()
    if source_upm <= 0:
        raise ValueError(f"{args.ttf}: invalid source UPM {source_upm}")
    if not source_order or source_order[0] != ".notdef":
        raise ValueError(f"{args.ttf}: GID 0 is not .notdef")
    if len(set(source_order)) != len(source_order):
        raise ValueError(f"{args.ttf}: duplicate original glyph names")

    cff = read_cff(Path(args.input))
    top = cff[cff.fontNames[0]]
    raw_charset = list(top.charset)
    if len(raw_charset) != len(source_order):
        raise ValueError(
            f"glyph count differs: raw CFF {len(raw_charset)}, TTF {len(source_order)}"
        )
    if raw_charset[0] != ".notdef":
        raise ValueError(f"{args.input}: CFF GID 0 is not .notdef")
    if len(set(raw_charset)) != len(raw_charset):
        raise ValueError(f"{args.input}: duplicate raw CFF glyph names")

    private_replacements, private_assignments, transformed_private_fields = make_scaled_private_dicts(
        top, source_upm, args.destination_upm
    )
    transformed_top_fields: list[str] = []
    for field in TOP_DIMENSION_FIELDS:
        if field in top.rawDict:
            setattr(top, field, scale_cff_value(top.rawDict[field], source_upm, args.destination_upm))
            transformed_top_fields.append(field)

    # The raw CFF FontMatrix is 1/source_upm.  The normalized CFF itself has
    # 1000 design units per em, hence a canonical 1/1000 matrix.
    top.FontMatrix = [1 / args.destination_upm, 0, 0, 1 / args.destination_upm, 0, 0]

    global_subrs = top.GlobalSubrs
    normalized_charstrings: dict[str, Any] = {}
    for gid, (raw_name, glyph_name) in enumerate(zip(raw_charset, source_order, strict=True)):
        raw_charstring = top.CharStrings[raw_name]
        raw_recording, raw_width = recording_and_width(raw_charstring)
        normalized_recording = scaled_recording(
            raw_recording, source_upm, args.destination_upm
        )
        normalized_width = scale_value(raw_width, source_upm, args.destination_upm)
        try:
            normalized_private = private_replacements[id(raw_charstring.private)]
        except KeyError as error:
            raise ValueError(f"GID {gid}: no scaled Private DICT") from error
        normalized_charstrings[glyph_name] = charstring_from_recording(
            normalized_recording, normalized_width, normalized_private, global_subrs
        )

    for owner, scaled_private in private_assignments:
        owner.Private = scaled_private

    # cffLib serializes this mapping in charset order when it is not indexed.
    # Restoring charset and the mapping together makes the GID/name relation
    # explicit rather than relying on tx's printed/generic names.
    top.charset = list(source_order)
    top.CharStrings.charStrings = normalized_charstrings
    top.CharStrings.charStringsAreIndexed = 0
    top.CharStrings.charStringsIndex = None
    write_cff(cff, Path(args.output))
    geometry_glyph_count = None
    if args.geometry_output is not None:
        geometry_glyph_count = write_geometry_sidecar(
            Path(args.output), Path(args.geometry_output)
        )

    return {
        "source_upm": source_upm,
        "destination_upm": args.destination_upm,
        "glyph_count": len(source_order),
        "top_fields": transformed_top_fields,
        "private_fields": sorted(transformed_private_fields),
        "geometry_glyph_count": geometry_glyph_count,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ttf", type=Path, required=True, help="original IPAmj TTF")
    parser.add_argument("--input", type=Path, required=True, help="raw tx CFF")
    parser.add_argument("--output", type=Path, required=True, help="normalized output CFF")
    parser.add_argument(
        "--geometry-output",
        type=Path,
        help="write source-GID/glyph-name/normalized-bbox-top sidecar",
    )
    parser.add_argument(
        "--destination-upm", type=int, default=DESTINATION_UPM, help="output design UPM"
    )
    args = parser.parse_args()
    if args.destination_upm <= 0:
        parser.error("--destination-upm must be positive")
    try:
        report = normalize(args)
    except (OSError, ValueError, KeyError) as error:
        print(f"normalize_ipamjm_cff.py: {error}", file=sys.stderr)
        return 1
    message = (
        "normalized {glyph_count} glyphs: {source_upm} UPM -> {destination_upm} UPM; "
        "top={top_fields}; private={private_fields}"
    )
    if report["geometry_glyph_count"] is not None:
        message += "; geometry={geometry_glyph_count} glyphs"
    print(message.format(**report), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
