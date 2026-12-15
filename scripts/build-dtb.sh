#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
variant=${1:-skio}
case "$variant" in
  skio|offloading) top=skio ;;
  baseline/idmauth|archive/refill-64b) top=reference ;;
  *) echo "usage: $0 [skio|offloading|archive/refill-64b|baseline/idmauth]" >&2; exit 2 ;;
esac
mp=hardware/mpsoc
ref=$(python3 -c 'import json,sys; print(json.load(open("configs/sources.json"))["mpsoc"][sys.argv[1]])' "$variant")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp hardware/boot/{pcw.dtsi,"$top".dts} "$work/"
git -C "$mp" show "$ref":fpga/shell/nf-pcie/dt/pl.dtsi >"$work/pl.dtsi"
git -C "$mp" show "$ref":bootstrap/dt-board/nf-pcie.dtsi >"$work/board.dtsi"
dt=$(git -C "$mp" rev-parse "$ref":bootstrap/dt-gen)
dt_data=device_tree/data
for file in zynqmp.dtsi zynqmp-clk-ccf.dtsi; do
  git -C "$mp/bootstrap/dt-gen" show "$dt:$dt_data/kernel_dtsi/2019.1/zynqmp/$file" >"$work/$file"
done
out="${2:-build/$variant}"
mkdir -p "$out"
cpp -I "$work" -E -P -x assembler-with-cpp "$work/$top.dts" |
  dtc -I dts -O dtb -o "$work/zynqmp.dtb" -
cp "$work/zynqmp.dtb" "$out/"
sha256sum "$out/zynqmp.dtb"
