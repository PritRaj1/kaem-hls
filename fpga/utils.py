from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np
import serial

# Sampler AXI map (matches uart_frame.py)
OFF_SAM = 0x00000000
SAM_CTRL = OFF_SAM + 0x00
SAM_Q = OFF_SAM + 0x10
SAM_U0 = OFF_SAM + 0x80

# From lut_sizes.h / uart_frame.py
Q = 20
P = 41
WIDTH = 64
HEIGHT = 64
CHANNELS = 3
N_BEATS = WIDTH * HEIGHT * CHANNELS  # 12288
N_BYTES = N_BEATS * 4
DEFAULT_BAUD = 921600

RUN_DIR = Path("data/kaem_celeb_a").resolve()
IMG_DIR = Path("images").resolve()
TCL_TEMPLATE = Path(__file__).with_name("test_board.tcl")
VIVADO = "vivado"


def float_to_q15(u: np.ndarray) -> np.ndarray:
    x = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0 - 2**-15)
    return np.rint(x * (2**15 - 1)).astype(np.uint16)


def jtag(lines: list[str], vivado: str = VIVADO) -> str:
    if not TCL_TEMPLATE.is_file():
        raise FileNotFoundError(f"Missing {TCL_TEMPLATE}")
    tcl = TCL_TEMPLATE.read_text()
    body = "\n".join(lines)
    tcl = tcl.replace("# Python codegen here", body)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".tcl", delete=False) as f:
        f.write(tcl)
        path = f.name

    try:
        result = subprocess.run(
            [vivado, "-mode", "batch", "-source", path, "-nolog", "-nojournal"],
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


def start_sampler(q: int, u_q15: np.ndarray, wait_ms: int = 5000, vivado: str = VIVADO) -> str:
    if u_q15.shape != (P,):
        raise ValueError(f"u_q15 shape {u_q15.shape}, expected ({P},)")

    lines = [f"jw $ax {SAM_Q:#x} {int(q) & 0xFFFF}"]

    # Two uint16 per AXI word (HLS packed array)
    for i in range((P + 1) // 2):
        lo = int(u_q15[2 * i]) & 0xFFFF
        hi = int(u_q15[2 * i + 1]) & 0xFFFF if (2 * i + 1) < P else 0
        word = lo | (hi << 16)
        addr = SAM_U0 + 4 * i
        lines.append(f"jw $ax {addr:#x} {word:#x}")

    lines += [
        f"jw $ax {SAM_CTRL:#x} 0x1",
        f"after {int(wait_ms)}",
        f'puts "CTRL_VAL [jr $ax {SAM_CTRL:#x}]"',
        f'puts "U0 [jr $ax {SAM_U0:#x}]"',
    ]
    return jtag(lines, vivado=vivado)


def load_output_scale() -> float:
    path = RUN_DIR / "output_scale.npy"
    return float(np.asarray(np.load(path)).reshape(-1)[0]) if path.is_file() else 1.0 / 127.0


def decode_frame(data: bytes) -> np.ndarray:
    """UART float32 LE bytes -> HWC image in [0, 1]."""
    if len(data) != N_BYTES:
        raise RuntimeError(f"expected {N_BYTES} bytes, got {len(data)}")

    x = np.frombuffer(data, dtype="<f4").astype(np.float32)
    img = x.reshape(CHANNELS, HEIGHT, WIDTH).transpose(1, 2, 0)
    return np.clip((img + 1.0) / 2.0, 0.0, 1.0)


def read_uart(port: str, baud: int, n: int, timeout: float) -> bytes:
    with serial.Serial(port, baud, timeout=timeout) as ser:
        ser.reset_input_buffer()
        return ser.read(n)
