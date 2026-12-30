# kaem-hls

HLS FPGA acceleration for [Kolmogorov-Arnold Energy Models](https://arxiv.org/abs/2506.14167), demonstrating low-latency generations and steerability.

The flow follows:

- Fast 16-bit Look-up Table (LUT) prior sampling (fitted after training in [thermo-ebms](https://github.com/PritRaj1/thermo-ebms/))
- Quantized neural network (QNN) acceleration using Brevitas/FINN for deconvolution generator/decoder

## Requirements

- [FINN](https://github.com/Xilinx/finn) (Docker flow)
- Xilinx Vivado / Vitis (version matching your install)
- Python env for this repo (`uv` / project deps)
- Trained KAEM run from thermo-ebms (Orbax checkpoint + config)

Optional env overrides (defaults are fine if paths match your machine):

```bash
export FINN_ROOT=$HOME/Work/finn
export FINN_XILINX_PATH=/opt/Xilinx
export FINN_XILINX_VERSION=2025.1
export KAEM_XILINX_REAL=/tools/Xilinx/2025.1
export KAEM_XILINX_USER=$HOME/.Xilinx
```

## Setup from thermo-ebms

```bash
uv sync
mkdir -p dat:> [!WARNING]
> a
cp -r /$PATH_TO/thermo-ebms/runs/kaem_celeb_a data/ # Edit
```

## Run

```bash
uv run python main.py                  # software/host: LUT prep + QAT + FINN prep
uv run python main.py --hls            # + Vitis sampler
uv run python main.py --bitstream      # + Vivado synth/impl/bit
uv run python main.py --program        # + program FPGA
uv run python main.py --all            # everything
```

Help:

```
usage: main.py [-h] [--hls] [--bitstream] [--program] [--all] [--skip-host]

KAEM-HLS (README flow)

options:
  -h, --help   show this help message and exit
  --hls        Vitis HLS sampler
  --bitstream  Vivado: stitch shell + design_1_wrapper + bitgen
  --program    Program FPGA
  --all        Host + HLS + bitstream + program
  --skip-host  Skip Python/FINN
```

## Run demo

```bash
uv run python demo.py --port /dev/ttyUSB0 # update with open serial port
```

<https://github.com/user-attachments/assets/6f40453e-61c6-48e4-9f86-cdcc11a430a8>
<p align="center"> <em> Work in progress: undertrained KAEM CelebA model running on FPGA. The GUI (<a href="./demo.py">demo.py</a>) lets you tune the latent prior sample: <code>q</code> to select a mixture component, <code>p</code> to select a latent dim, and <code>u</code> to vary the uniform noise input to the inverse-transform sampling LUT. This effectively moves the generated sample across quantiles of the selected latent density. Low-latency FPGA inference enables a high sample refresh rate.</em> </p>

## [OPTIONAL:] Manual HLS and Rewiring

### Vitis

Run synthesis in Vitis HLS to produce the latent prior sampler:

```bash
vitis-run --mode hls --tcl vivado/hls/sampler.tcl
```

### Vivado

```bash
vivado /tmp/finn_dev_$USER/vivado_stitch_proj_*/finn_vivado_stitch_proj.xpr
```

1. Add constraints for [desired FPGA](https://www.amd.com/en/developer/resources/adaptive-socs-and-fpgas/package-pinout-files/kintex-7-package-device-pinout-files.html), using `Add Sources`. An example has been provided for my board (xc7k325tffg676-2) [here](./vivado/board.xdc).
2. Add design files for the sampler with `Settings -> IP -> Repository` @ [`sampler_hls`](./sampler_hls). Additionally source the design files: [vivado/kaem_bd](./vivado/kaem_bd) and [vivado/rtl/axis2uart.v](vivado/rtl/axis2uart.v), using  `Add Sources`.
3. Open the `design_1` board design from kaem_bd. Also check the BRAM block, should init from `build/lut_assets/lut.coe` and match the [lut_sizes.h](./vivado/hls/lut_sizes.h) width/depth configs. Create HDL wrapper and set `design_1_wrapper` as top.
4. `Run Synthesis`
5. `Run Implementation`
6. `Generate bitstream`
7. `Program board`
