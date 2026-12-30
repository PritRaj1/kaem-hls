from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FINN = Path(os.environ.get("FINN_ROOT", Path.home() / "Work" / "finn"))
WORKSPACE = os.environ.get("KAEM_WORKSPACE", "/workspace/kaem-hls")
SCRIPTS = ROOT / "scripts"


def run(cmd: list[str], cwd: Path | None = None, env: dict | None = None) -> None:
    print(f"\n{'=' * 60}\n{' '.join(cmd)}\n{'=' * 60}\n", flush=True)
    subprocess.run(cmd, check=True, cwd=cwd or ROOT, env=env)


def host_pipeline() -> None:
    """Quant + LUT + FINN docker (produces stitch .xpr under /tmp/finn_dev_*)."""
    for name in ("flax_import.py", "qat.py", "quantize_net.py", "quality_check.py", "mk_lut.py"):
        script = SCRIPTS / name
        if script.is_file():
            run([sys.executable, str(script)])

    xilinx_user = Path(os.environ.get("KAEM_XILINX_USER", Path.home() / ".Xilinx"))
    license_file = os.environ.get("XILINXD_LICENSE_FILE", str(xilinx_user / "Xilinx.lic"))
    env = os.environ.copy()
    env["FINN_XILINX_PATH"] = os.environ.get("FINN_XILINX_PATH", "/opt/Xilinx")
    env["FINN_XILINX_VERSION"] = os.environ.get("FINN_XILINX_VERSION", "2025.1")
    env["FINN_SKIP_DEP_REPOS"] = "1"
    env["FINN_DOCKER_EXTRA"] = (
        f"-v {ROOT}:{WORKSPACE} "
        f"-v {xilinx_user}:{xilinx_user} "
        f"-v {xilinx_user}:/root/.Xilinx "
        f"-e XILINXD_LICENSE_FILE={license_file}"
    )
    run(
        ["bash", str(FINN / "run-docker.sh"), "bash", f"{WORKSPACE}/finn/run_finn.sh"],
        cwd=FINN,
        env=env,
    )


def vitis_hls() -> None:
    run(
        [
            "vitis-run",
            "--mode",
            "hls",
            "--tcl",
            str(ROOT / "vivado" / "hls" / "sampler.tcl"),
        ]
    )


def latest_stitch_xpr() -> Path:
    user = os.environ.get("USER", "*")
    matches = sorted(
        Path("/tmp").glob(f"finn_dev_{user}/vivado_stitch_proj_*/finn_vivado_stitch_proj.xpr"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )

    if not matches:
        matches = sorted(
            Path("/tmp").glob("finn_dev_*/vivado_stitch_proj_*/finn_vivado_stitch_proj.xpr"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )

    if not matches:
        raise SystemExit("No FINN stitch .xpr — run without --skip-host first")

    return matches[0]


def vivado_bitstream() -> None:
    xpr = latest_stitch_xpr()
    run(
        [
            "vivado",
            "-mode",
            "batch",
            "-source",
            str(ROOT / "vivado" / "build_bit.tcl"),
            "-tclargs",
            str(xpr),
        ]
    )


def vivado_program() -> None:
    run(["vivado", "-mode", "batch", "-source", str(ROOT / "vivado" / "program.tcl")])


def main() -> None:
    ap = argparse.ArgumentParser(description="KAEM-HLS (README flow)")
    ap.add_argument("--hls", action="store_true", help="Vitis HLS sampler")
    ap.add_argument(
        "--bitstream",
        action="store_true",
        help="Vivado: stitch shell + design_1_wrapper + bitgen",
    )
    ap.add_argument("--program", action="store_true", help="Program FPGA")
    ap.add_argument("--all", action="store_true", help="Host + HLS + bitstream + program")
    ap.add_argument("--skip-host", action="store_true", help="Skip Python/FINN")
    args = ap.parse_args()
    if args.all:
        args.hls = args.bitstream = args.program = True

    if not args.skip_host:
        host_pipeline()
    if args.hls:
        vitis_hls()
    if args.bitstream:
        vivado_bitstream()
    if args.program:
        vivado_program()


if __name__ == "__main__":
    main()
