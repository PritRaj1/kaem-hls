from __future__ import annotations

import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import serial

# AXI addr offsets
OFF_SAM = 0x00000000
SAM_CTRL = OFF_SAM + 0x00
SAM_Q = OFF_SAM + 0x10
SAM_U0 = OFF_SAM + 0x80

Q = 20
P = 41
WIDTH = 64
HEIGHT = 64
CHANNELS = 3
N_BEATS = WIDTH * HEIGHT * CHANNELS
N_BYTES = N_BEATS * 4
DEFAULT_BAUD = 2000000
VIVADO = "vivado"

SESSION_TCL = Path(__file__).with_name("session.tcl")
RUN_DIR = Path("data/kaem_celeb_a").resolve()


def float_to_q15(u: np.ndarray) -> np.ndarray:
    x = np.clip(np.asarray(u, dtype=np.float64), 0.0, 1.0 - 2**-15)
    return np.rint(x * (2**15 - 1)).astype(np.uint16)


def decode_frame(data: bytes) -> np.ndarray:
    if len(data) != N_BYTES:
        raise RuntimeError(f"expected {N_BYTES} bytes, got {len(data)}")

    x = np.frombuffer(data, dtype="<f4").astype(np.float32)
    img = x.reshape(CHANNELS, HEIGHT, WIDTH).transpose(1, 2, 0)
    return np.clip((img + 1.0) / 2.0, 0.0, 1.0)


def read_uart(port: str, baud: int, n: int, timeout: float) -> bytes:
    with serial.Serial(port, baud, timeout=timeout) as ser:
        ser.reset_input_buffer()
        return ser.read(n)


def load_inv_cdf_lut() -> np.ndarray | None:
    path = RUN_DIR / "inv_cdf_lut.npy"
    if not path.is_file():
        return None

    lut = np.load(path)
    if lut.ndim != 3:
        return None

    return lut


class VivadoSession:
    def __init__(self, vivado: str = VIVADO, ready_timeout: float = 120.0):
        if not SESSION_TCL.is_file():
            raise FileNotFoundError(f"Missing {SESSION_TCL}")

        self._lock = threading.Lock()
        self.proc = subprocess.Popen(
            [vivado, "-mode", "tcl", "-nolog", "-nojournal"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert self.proc.stdin and self.proc.stdout
        src = SESSION_TCL.resolve().as_posix()
        self._run(f'source "{src}"\n', wait_token="__KAEM_READY__", timeout=ready_timeout)

    def _run(self, tcl: str, wait_token: str, timeout: float) -> str:
        assert self.proc.stdin and self.proc.stdout
        if not tcl.endswith("\n"):
            tcl += "\n"

        self.proc.stdin.write(tcl)
        self.proc.stdin.flush()
        out: list[str] = []
        t0 = time.time()
        while time.time() - t0 < timeout:
            line = self.proc.stdout.readline()
            if not line and self.proc.poll() is not None:
                raise RuntimeError("Vivado exited early:\n" + "".join(out))

            out.append(line)
            if wait_token in line:
                return "".join(out)

        raise TimeoutError(f"Vivado timeout waiting for {wait_token}")

    def start_sampler(self, q: int, u_q15: np.ndarray, poll_ms: int = 2000) -> str:
        if u_q15.shape != (P,):
            raise ValueError(f"u_q15 shape {u_q15.shape}, expected ({P},)")

        # Two uint16 per AXI word (HLS packed array)
        lines = [f"jw $ax {SAM_Q:#x} {int(q) & 0xFFFF}"]
        for i in range((P + 1) // 2):
            lo = int(u_q15[2 * i]) & 0xFFFF
            hi = int(u_q15[2 * i + 1]) & 0xFFFF if (2 * i + 1) < P else 0
            word = lo | (hi << 16)
            lines.append(f"jw $ax {SAM_U0 + 4 * i:#x} {word:#x}")

        lines += [
            f"jw $ax {SAM_CTRL:#x} 0x1",
            "set _t 0",
            (
                f"while {{($_t < {int(poll_ms)}) && "
                f"(([jr $ax {SAM_CTRL:#x}] & 0x2) == 0)}} {{ after 1; incr _t }}"
            ),
            f'puts "CTRL_VAL [jr $ax {SAM_CTRL:#x}]"',
            "puts __KAEM_DONE__",
            "flush stdout",
        ]

        with self._lock:
            return self._run("\n".join(lines) + "\n", wait_token="__KAEM_DONE__", timeout=60.0)

    def close(self) -> None:
        try:
            with self._lock:
                if self.proc.poll() is None and self.proc.stdin:
                    self.proc.stdin.write("close_hw_manager\nexit\n")
                    self.proc.stdin.flush()
                    self.proc.wait(timeout=15)

        except (OSError, subprocess.TimeoutExpired, BrokenPipeError):
            self.proc.kill()


@dataclass
class FpgaConfig:
    port: str = "/dev/ttyUSB0"
    baud: int = DEFAULT_BAUD
    timeout: float = 30.0
    poll_ms: int = 2000
    vivado: str = VIVADO


_session: VivadoSession | None = None


def get_session(cfg: FpgaConfig) -> VivadoSession:
    global _session
    if _session is None:
        print("Opening Vivado JTAG session...", flush=True)
        _session = VivadoSession(vivado=cfg.vivado)
        print("Vivado session ready.", flush=True)

    return _session


def close_session() -> None:
    global _session
    if _session is not None:
        _session.close()
        _session = None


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
    sess = get_session(cfg)

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(read_uart, cfg.port, cfg.baud, N_BYTES, cfg.timeout)
        time.sleep(0.05)  # arm UART before ap_start
        sess.start_sampler(int(q), u_q15, poll_ms=cfg.poll_ms)
        data = fut.result(timeout=cfg.timeout + 5)

    if len(data) != N_BYTES:
        raise RuntimeError(f"UART got {len(data)} bytes, expected {N_BYTES}")

    return decode_frame(data)
