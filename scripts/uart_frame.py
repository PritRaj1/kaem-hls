from __future__ import annotations

import argparse
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import serial
from utils import IMG_DIR, RUN_DIR

VIVADO = "vivado"
TCL_TEMPLATE = Path(__file__).with_name("test_board.tcl")

# Sampler (JTAG AXI)
OFF_SAM = 0x00000000
SAM_CTRL = OFF_SAM + 0x00
SAM_Q = OFF_SAM + 0x10
SAM_U0 = OFF_SAM + 0x80

# KAEM / frame
P = 41
WIDTH = 64
HEIGHT = 64
CHANNELS = 3
N_BEATS = WIDTH * HEIGHT * CHANNELS  # 12288
N_BYTES = N_BEATS * 4  # axis2uart sends 4 UART bytes per 32-bit beat


def jtag(lines: list[str]) -> str:
    tcl = TCL_TEMPLATE.read_text()
    body = "\n".join(lines)
    tcl = tcl.replace("# Python codegen here", body)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".tcl", delete=False) as f:
        f.write(tcl)
        path = f.name

    try:
        result = subprocess.run(
            [VIVADO, "-mode", "batch", "-source", path, "-nolog", "-nojournal"],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout

    except subprocess.CalledProcessError as e:
        print("Vivado failed:")
        print(e.stdout)
        print(e.stderr)
        raise

    finally:
        Path(path).unlink(missing_ok=True)


def float_to_q15(u: np.ndarray) -> np.ndarray:
    x = np.clip(u, 0.0, 1.0 - 2**-15)
    return np.rint(x * (2**15 - 1)).astype(np.uint16)


def start_sampler(q: int, u_q15: np.ndarray, wait_ms: int = 15000) -> None:
    if u_q15.shape != (P,):
        raise ValueError(f"u_q15 shape {u_q15.shape}, expected ({P},)")

    lines = [f"jw $ax {SAM_Q:#x} {q & 0xFFFF}"]
    for n in range(P):
        val = int(u_q15[n]) & 0xFFFF
        lines.append(f"jw $ax {SAM_U0 + 4 * n:#x} {val:#x}")

    lines += [
        f"jw $ax {SAM_CTRL:#x} 0x1",
        f"after {wait_ms}",
        f'puts "CTRL_VAL [jr $ax {SAM_CTRL:#x}]"',
        f'puts "U0 [jr $ax {SAM_U0:#x}]"',
    ]

    out = jtag(lines)
    print(out)

    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if "CTRL_VAL" in stripped:
            ctrl_val = int(stripped.split()[-1], 16)
            ap_done = (ctrl_val >> 1) & 1
            ap_idle = (ctrl_val >> 2) & 1
            print(f"Control Register: 0x{ctrl_val:08x} (ap_done={ap_done}, ap_idle={ap_idle})")
            if not ap_done and not ap_idle:
                raise RuntimeError(
                    f"Sampler finished with invalid control status: 0x{ctrl_val:08x}."
                )
            break


def read_uart(port: str, baud: int, n: int, timeout: float) -> bytes:
    with serial.Serial(port, baud, timeout=timeout) as ser:
        ser.reset_input_buffer()
        return ser.read(n)


def load_output_scale() -> float:
    """Map FINN INT8 codes back to ~[-1, 1] for display."""
    path = RUN_DIR / "output_scale.npy"
    if path.is_file():
        s = float(np.asarray(np.load(path)).reshape(-1)[0])
        print(f"output_scale from {path}: {s:.8e}")
        return s

    # int8 HardTanh fallback
    s = 1.0 / 127.0
    print(f"no {path}; using fallback output_scale={s:.8e}")
    return s


def save_frame(data: bytes, out_png: Path) -> np.ndarray:
    if len(data) != N_BYTES:
        raise RuntimeError(f"expected {N_BYTES} bytes, got {len(data)}")

    # Sign-extended INT8 in each 32-bit little-endian beat
    words = np.frombuffer(data, dtype="<i4")
    x_i8 = np.clip(words, -128, 127).astype(np.int8)
    print(
        "int8",
        x_i8.shape,
        "min/max",
        int(x_i8.min()),
        int(x_i8.max()),
        "unique",
        len(np.unique(x_i8)),
    )

    scale = load_output_scale()
    x = x_i8.astype(np.float32) * np.float32(scale)
    print(
        "float",
        x.shape,
        "min/max",
        float(x.min()),
        float(x.max()),
        "mean",
        float(x.mean()),
    )

    img = x.reshape(CHANNELS, HEIGHT, WIDTH).transpose(1, 2, 0)
    img = np.clip((img + 1.0) / 2.0, 0.0, 1.0)

    print("shape", img.shape)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    plt.figure(figsize=(7, 7))
    plt.imshow(img)
    plt.title("UART out frame (INT8 dequant)")
    plt.axis("off")
    plt.tight_layout()
    plt.savefig(out_png, dpi=150)
    plt.close()
    print("wrote", out_png)
    return img


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", default="/dev/ttyUSB0")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--q", type=int, default=0)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--u-const", type=float, default=None)
    p.add_argument("--timeout", type=float, default=90.0)
    p.add_argument("--out", type=Path, default=IMG_DIR / "uart_frame.png")
    args = p.parse_args()

    rng = np.random.default_rng(args.seed)
    if args.u_const is not None:
        u = np.full(P, float(args.u_const), dtype=np.float64)
    else:
        u = rng.random(P, dtype=np.float64)

    u_q15 = float_to_q15(u)
    print("u_q15[:8]", u_q15[:8].tolist())
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(read_uart, args.port, args.baud, N_BYTES, args.timeout)
        print(f"listening on {args.port} @ {args.baud} for {N_BYTES} bytes...")
        print(f"starting sampler q={args.q}...")
        start_sampler(args.q, u_q15)
        data = fut.result(timeout=args.timeout + 5)

    print("UART got", len(data), "bytes")
    save_frame(data, args.out)


if __name__ == "__main__":
    main()
