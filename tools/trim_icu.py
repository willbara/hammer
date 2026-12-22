# SPDX-License-Identifier: GPL-3.0-or-later
"""Empty the parts of a bundled libicudata that Hammer never uses. build.sh runs this on its own staged copy.

Qt asks ICU for sorting, upper and lower case, and legacy text encodings. Most of the 32 MB are translations,
currencies, units and encodings. The library keeps its size, but the emptied parts compress to nothing."""

import struct
import sys
from pathlib import Path

KEEP = (
    "coll/",
    "cnvalias.icu",
    "currencyNumericCodes.res",
    "genderList.res",
    "icustd.res",
    "icuver.res",
    "keyTypeData.res",
    "likelySubtags.res",
    "metadata.res",
    "nfc.nrm",
    "nfkc.nrm",
    "nfkc_cf.nrm",
    "numberingSystems.res",
    "pool.res",
    "res_index.res",
    "root.res",
    "supplementalData.res",
    "timezoneTypes.res",
    "uemoji.icu",
    "ulayout.icu",
    "zoneinfo64.res",
)


def trim(data):
    """The library with a shorter table of contents. Every item that stays keeps its place."""
    data = bytearray(data)
    start = data.index(b"CmnD") - 12
    contents = start + struct.unpack_from("<H", data, start)[0]
    count = struct.unpack_from("<I", data, contents)[0]
    items = [struct.unpack_from("<II", data, contents + 4 + 8 * i) for i in range(count)]
    kept = []
    for i, (name, place) in enumerate(items):
        at = contents + name
        path = data[at : data.index(0, at)].decode().split("/", 1)[1]
        if path.startswith(KEEP) or i == count - 1:  # The size of the last item is not recorded.
            kept.append((name, place))
        else:
            end = items[i + 1][1]
            data[contents + place : contents + end] = bytes(end - place)
    if len(kept) < 50:
        raise SystemExit("Unexpected ICU data. Check KEEP against this version.")
    table = struct.pack("<I", len(kept)) + b"".join(struct.pack("<II", *item) for item in kept)
    data[contents : contents + len(table)] = table
    return bytes(data)


if __name__ == "__main__":
    library = Path(sys.argv[1])
    library.write_bytes(trim(library.read_bytes()))
