# Source provenance

SKIO starts a separate publication history from source snapshots. Development
repositories remain independently maintained; their Git histories are not
imported into this repository.

- `rtl/` comes from the DBChecker `mpsoc-nc` working tree.
- `software/dpdk/` comes from the DPDK `dbchecker-dev` working tree, based on
  upstream DPDK v25.07.

Exact base commits and included worktree modifications are recorded in
[`SOURCE_VERSIONS.json`](../SOURCE_VERSIONS.json). Both components include the
matching change from packed 8-bit refill statistics to four 32-bit counters.
These sources therefore include changes beyond the recorded base commits.

The DPDK DASICS example is excluded from the snapshot, including its Makefile,
Meson file and source. Its directory is absent from the DPDK example build list.
No original Git objects or history are included. Source-repository CI workflows
are omitted because their release actions belong to the development projects.

The RTL simulation script uses paths relative to itself; historical absolute
paths in generated comments were removed. The RTL ignore rules were replaced
with rules for build outputs. New component build scripts and documentation live
at the SKIO root.

Existing source attribution is retained. The release does not contain either
SoC project, development build caches, FPGA images or private workspace notes.
