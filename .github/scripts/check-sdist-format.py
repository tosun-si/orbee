"""Every header of the sdists in dist/ is pax (POSIX.1-2001), as the sdist spec requires: no GNU or V7 headers.

PyPI warns on GNU headers today and will refuse them; run after `uv build`.
"""

import gzip
import pathlib
import sys
import tarfile

PAX_MAGIC = b"ustar\x0000"
"""The magic and version of a POSIX header, at offset 257; GNU writes `ustar  \\0`, V7 nothing."""

status = 0
sdists = sorted(pathlib.Path("dist").glob("*.tar.gz"))
if not sdists:
    print("::error::no sdist in dist/")
    sys.exit(1)
for sdist in sdists:
    raw = gzip.decompress(sdist.read_bytes())
    with tarfile.open(sdist) as archive:
        offsets = [member.offset for member in archive.getmembers()]
    bad = [offset for offset in offsets if raw[offset + 257 : offset + 265] != PAX_MAGIC]
    if bad:
        print(f"::error file=pyproject.toml::{sdist.name}: {len(bad)} of {len(offsets)} headers are not pax")
        status = 1
    else:
        print(f"{sdist.name}: {len(offsets)} headers, all pax")
sys.exit(status)
