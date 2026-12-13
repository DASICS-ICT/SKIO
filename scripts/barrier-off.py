"""Recreate the dperf barrier-off control from an unstripped breakdown build."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

if len(sys.argv) != 2:
    sys.exit("usage: python3 scripts/barrier-off.py DIR   (expects DIR/bin/dperf-breakdown.debug)")
HERE = Path(sys.argv[1])
# Change exactly two instructions; all compiler memory constraints stay intact.
import struct
blob = bytearray((HERE / 'bin/dperf-breakdown.debug').read_bytes())
symbols = {}
for line in subprocess.check_output(['aarch64-linux-gnu-nm', '-n', str(HERE / 'bin/dperf-breakdown.debug')], text=True).splitlines():
    fields = line.split()
    if len(fields) == 3 and fields[2].startswith('dbchecker_diag_'):
        symbols[fields[2]] = int(fields[0], 16)
phoff = struct.unpack_from('<Q', blob, 32)[0]
phsize, phnum = struct.unpack_from('<HH', blob, 54)
changes = []
for name in ('dbchecker_diag_alloc_fence', 'dbchecker_diag_free_fence'):
    addr = symbols[name]
    for i in range(phnum):
        ptype, flags, off, va, pa, fs, ms, align = struct.unpack_from('<IIQQQQQQ', blob, phoff+i*phsize)
        if ptype == 1 and va <= addr < va+fs:
            loc = off+addr-va
            if struct.unpack_from('<I', blob, loc)[0] != 0xd50332bf:
                raise ValueError(name)
            struct.pack_into('<I', blob, loc, 0xd503201f)
            changes.append({'symbol':name,'address':addr,'file_offset':loc,'before':'dmb oshst','after':'nop'})
            break
    else:
        raise RuntimeError(name)
(HERE / 'barrier-patches.json').write_text(json.dumps(changes, indent=2)+'\n')
(HERE / 'bin/dperf-breakdown-off.debug').write_bytes(blob)
shutil.copy2(HERE / 'bin/dperf-breakdown-off.debug', HERE / 'bin/dperf-breakdown-off')
(HERE / 'bin/dperf-breakdown-off').chmod(0o755)
subprocess.run(['aarch64-linux-gnu-strip', str(HERE / 'bin/dperf-breakdown-off')], check=True)
