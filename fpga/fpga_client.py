from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
import serial

from .utils import (
    N_BYTES,
    VIVADO,
    P,
    Q,
    decode_frame,
    float_to_q15,
    load_output_scale,
    start_sampler,
)


@dataclass
class FpgaConfig:
    port: str = "/dev/ttyUSB0"
    baud: int = 115200
    timeout: float = 90.0
    wait_ms: int = 5000
    vivado: str = VIVADO


def read_uart(port: str, baud: int, n: int, timeout: float) -> bytes:
    with serial.Serial(port, baud, timeout=timeout) as ser:
        ser.reset_input_buffer()
        return ser.read(n)


def generate(
    q: int,
    u: np.ndarray | list[float],
    cfg: FpgaConfig | None = None,
) -> np.ndarray:
    """
    Run one sample on the board.

    q: mixture component in [0, Q)
    u: length-P vector in [0, 1]
    returns: (H, W, C) float image in [0, 1]
    """
    cfg = cfg or FpgaConfig()
    u = np.asarray(u, dtype=np.float64).reshape(-1)
    if u.shape != (P,):
        raise ValueError(f"u shape {u.shape}, expected ({P},)")
    if not (0 <= int(q) < Q):
        raise ValueError(f"q={q} out of range [0, {Q})")

    u_q15 = float_to_q15(u)
    load_output_scale()

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(read_uart, cfg.port, cfg.baud, N_BYTES, cfg.timeout)
        start_sampler(int(q), u_q15, wait_ms=cfg.wait_ms, vivado=cfg.vivado)
        data = fut.result(timeout=cfg.timeout + 5)

    if len(data) != N_BYTES:
        raise RuntimeError(f"UART got {len(data)} bytes, expected {N_BYTES}")

    return decode_frame(data)
