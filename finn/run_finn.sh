#!/bin/sh
set -eu
cd /workspace/kaem-hls

export FINN_XILINX_VERSION="${FINN_XILINX_VERSION:-2025.1}"
export VIVADO_PATH="${VIVADO_PATH:-/opt/Xilinx/${FINN_XILINX_VERSION}/Vivado}"
export HLS_PATH="${HLS_PATH:-/opt/Xilinx/${FINN_XILINX_VERSION}/Vitis}"
export VITIS_PATH="${VITIS_PATH:-$HLS_PATH}"

# shellcheck source=/dev/null
. "$VIVADO_PATH/settings64.sh"

# shellcheck source=/dev/null
. "$HLS_PATH/settings64.sh"

python3 finn/prep.py
python3 finn/make_dataflow.py
python3 finn/verify.py
python3 finn/fpga_ip.py
