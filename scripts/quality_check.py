from __future__ import annotations

import numpy as np
import torch
from utils import IMG_DIR, QAT_CKPT, RUN_DIR, config, plot_sample

from kaem_hls import GENFloat, QuantGEN, load_weights, make_gen_spec, unwrap_quant

P_EXPECTED = 41


def q15_to_idx(u_q15: np.ndarray, L: int) -> np.ndarray:
    return ((u_q15.astype(np.int64) * (L - 1)) >> 15).clip(0, L - 1)


def main() -> None:
    lut = np.load(RUN_DIR / "inv_cdf_lut.npy").astype(np.float32)
    scale = float(np.load(RUN_DIR / "input_scale.npy").reshape(-1)[0])
    _Q, P, L = lut.shape
    assert P == P_EXPECTED, (P, P_EXPECTED)

    # Same u path as uart_frame + sampler
    rng = np.random.default_rng(0)
    u = rng.random(P)
    u_q15 = np.rint(np.clip(u, 0.0, 1.0 - 2**-15) * (2**15 - 1)).astype(np.uint16)
    idx = q15_to_idx(u_q15, L)
    q = 0

    z_f = lut[q, np.arange(P), idx]
    z_i8 = np.clip(np.round(z_f / scale), -128, 127).astype(np.int8)
    z_deq = z_i8.astype(np.float32) * np.float32(scale)

    print("scale", scale)
    print("u_q15[:8]", u_q15[:8].tolist())
    print("idx[:8]", idx[:8].tolist(), "unique bins", len(np.unique(idx)))
    print("z_f  min/max", float(z_f.min()), float(z_f.max()))
    print("z_i8 min/max", int(z_i8.min()), int(z_i8.max()))
    print("z_deq min/max", float(z_deq.min()), float(z_deq.max()))
    print("max |z_f - z_deq|", float(np.max(np.abs(z_f - z_deq))))

    layers = make_gen_spec(config.model.gen, config.model.z_dim, sum_latent=False)
    float_gen = GENFloat(layers)
    quant_gen = QuantGEN(layers)
    load_weights(float_gen, RUN_DIR / "flax_weights")
    load_weights(quant_gen, RUN_DIR / "flax_weights")

    if QAT_CKPT.is_file():
        ckpt = torch.load(QAT_CKPT, map_location="cpu", weights_only=False)
        quant_gen.load_state_dict(ckpt["state_dict"], strict=True)
        print(f"loaded QAT {QAT_CKPT} (steps={ckpt.get('steps')})")
        if "input_scale" in ckpt:
            ckpt_scale = float(np.asarray(ckpt["input_scale"]).reshape(-1)[0])
            if abs(ckpt_scale - scale) > 1e-6:
                print(
                    f"warn: input_scale.npy={scale:.8e} vs qat ckpt={ckpt_scale:.8e} "
                    "(prefer scale from quantize_net after QAT)"
                )

    else:
        print(f"no QAT ckpt at {QAT_CKPT}; using PTQ flax weights only")

    float_gen.eval()
    quant_gen.eval()

    z = torch.from_numpy(z_deq.reshape(1, P, 1, 1))
    with torch.no_grad():
        y_f = float_gen(z).cpu().numpy()
        y_q = unwrap_quant(quant_gen(z)).cpu().numpy()

    diff = np.abs(y_f - y_q)
    print("y_f min/max", float(y_f.min()), float(y_f.max()))
    print("y_q min/max", float(y_q.min()), float(y_q.max()))
    print("max abs", float(diff.max()), "mean abs", float(diff.mean()))

    IMG_DIR.mkdir(parents=True, exist_ok=True)
    title = "Q15 -> int8 dequant path"
    if QAT_CKPT.is_file():
        title += " (QAT)"

    plot_sample(y_f, y_q, title, IMG_DIR / "lut_path.png")
    np.save(RUN_DIR / "lut_path_z.npy", z_deq.astype(np.float32))
    np.save(RUN_DIR / "lut_path_y.npy", y_q.astype(np.float32))
    print("wrote", IMG_DIR / "lut_path.png")


if __name__ == "__main__":
    main()
