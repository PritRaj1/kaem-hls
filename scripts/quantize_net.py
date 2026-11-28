import numpy as np
import torch
from brevitas.export import export_qonnx
from brevitas.graph.calibrate import calibration_mode
from utils import (
    IMG_DIR,
    RUN_DIR,
    SEED,
    WEIGHT_DIR,
    _load_prior,
    config,
    plot_sample,
    sample_batch_float,
    sample_batch_hw,
)

from kaem_hls import (
    GENFloat,
    QuantGEN,
    load_weights,
    make_gen_spec,
    stamp_tconv_attrs,
    unwrap_quant,
)


def compare_outputs(
    reference: torch.Tensor,
    quantized: torch.Tensor,
) -> None:
    ref = reference.detach().cpu().numpy().astype(np.float32)
    quant = unwrap_quant(quantized).detach().cpu().numpy().astype(np.float32)

    if ref.shape != quant.shape:
        raise RuntimeError(
            f"Output shape mismatch:\nFloat:     {ref.shape}\nQuantized: {quant.shape}"
        )

    diff = np.abs(ref - quant)
    max_abs = float(diff.max())
    mean_abs = float(diff.mean())

    print()
    print(f"Max abs error:    {max_abs:.8e}")
    print(f"Mean abs error:   {mean_abs:.8e}")
    print(f"Reference min:    {ref.min():.8f}")
    print(f"Reference max:    {ref.max():.8f}")
    print(f"Quantized min:    {quant.min():.8f}")
    print(f"Quantized max:    {quant.max():.8f}")

    if not np.isfinite(max_abs):
        raise RuntimeError("Quantized output contains NaN or Inf")

    np.save(RUN_DIR / "torch_float_output.npy", ref)
    np.save(RUN_DIR / "torch_quant_output.npy", quant)

    print()
    print(f"Saved float:     {RUN_DIR / 'torch_float_output.npy'}")
    print(f"Saved quantized: {RUN_DIR / 'torch_quant_output.npy'}")
    plot_sample(
        ref,
        quant,
        "8-bit weights / 8-bit acts (HW LUT path)",
        IMG_DIR / "error.png",
    )


def build_models() -> tuple[GENFloat, QuantGEN]:
    z_dim = config.model.z_dim
    layers = make_gen_spec(config.model.gen, z_dim, sum_latent=False)
    float_gen = GENFloat(layers)
    quant_gen = QuantGEN(layers)
    return float_gen, quant_gen


def _plain(t: torch.Tensor) -> torch.Tensor:
    if hasattr(t, "value"):
        t = t.value
    return t.detach()


def compare_traces(float_gen: GENFloat, quant_gen: QuantGEN, z: torch.Tensor) -> None:
    print()
    print("=" * 80)
    print("LAYER-BY-LAYER CHECK")
    print("=" * 80)

    def run(model, names):
        out = [("input", z.detach().clone())]
        x = z
        for name, op in zip(names, model.ops):
            x = op(x)
            out.append((name, _plain(x).clone()))
        return out

    float_names = []
    for i, op in enumerate(float_gen.ops):
        float_names.append(type(op).__name__ + f" {i}")

    float_trace = run(float_gen, float_names)
    quant_trace = quant_gen.forward_trace(z)
    float_keep = [(n, t) for n, t in float_trace if "Identity" not in n]
    quant_keep = [
        (n, t)
        for n, t in quant_trace
        if not any(s.lower() in n.lower() for s in ("actquant", "activation quant"))
    ]

    n = min(len(float_keep), len(quant_keep))
    first = True
    for i in range(n):
        fn, fx = float_keep[i]
        qn, qx = quant_keep[i]
        print()
        print(f"[{i}] float={fn}  |  quant={qn}")
        if fx.shape != qx.shape:
            print("    SHAPE MISMATCH")
            print(f"    float {tuple(fx.shape)}  quant {tuple(qx.shape)}")
            continue

        diff = torch.abs(fx - qx)
        print(f"    shape:      {tuple(fx.shape)}")
        print(f"    float:      [{float(fx.min()):+.6f}, {float(fx.max()):+.6f}]")
        print(f"    quantized:  [{float(qx.min()):+.6f}, {float(qx.max()):+.6f}]")
        print(f"    max error:  {float(diff.max()):.8e}")
        print(f"    mean error: {float(diff.mean()):.8e}")

        is_image = fx.ndim == 4 and fx.shape[1] == 3
        limit = 0.25 if is_image else 20.0
        if float(diff.max()) > limit:
            print("    <<< LARGE ERROR <<<")
            if first:
                print("    <<< FIRST LARGE ERROR <<<")
                first = False

    print("=" * 80)


def _read_input_scale(quant_gen: QuantGEN) -> float:
    s = quant_gen.inp.act_quant.scale()
    return float(s.detach().cpu().numpy().reshape(-1)[0])


def main() -> None:
    lut, alpha = _load_prior()
    rng = np.random.default_rng(SEED)

    float_gen, quant_gen = build_models()
    load_weights(float_gen, WEIGHT_DIR)
    load_weights(quant_gen, WEIGHT_DIR)
    float_gen.eval()
    quant_gen.eval()

    qat_path = RUN_DIR / "quant_gen_qat.pt"
    if qat_path.is_file():
        ckpt = torch.load(qat_path, map_location="cpu", weights_only=False)
        quant_gen.load_state_dict(ckpt["state_dict"], strict=True)
        print(f"loaded QAT weights from {qat_path} (steps={ckpt.get('steps')})")
    else:
        print(f"no QAT ckpt at {qat_path}; PTQ calib only")

    print()
    print("1. calibrate input scale on float LUT z")
    with torch.no_grad(), calibration_mode(quant_gen):
        for _ in range(20):
            quant_gen(sample_batch_float(lut, alpha, 32, rng))

    scale = _read_input_scale(quant_gen)
    print(f"bootstrap input_scale={scale:.8e}")

    print()
    print("2. recalibrate on int8 LUT")
    with torch.no_grad(), calibration_mode(quant_gen):
        for _ in range(20):
            quant_gen(sample_batch_hw(lut, alpha, scale, 32, rng))

    scale = _read_input_scale(quant_gen)
    np.save(RUN_DIR / "input_scale.npy", np.float32(scale))
    print(f"final input_scale={scale:.8e} -> {RUN_DIR / 'input_scale.npy'}")

    z = sample_batch_hw(lut, alpha, scale, 32, rng)
    print(f"Input shape (HW path): {tuple(z.shape)}")

    print()
    print("Running float gen")
    with torch.no_grad():
        float_y = float_gen(z)

    print("Running quantized gen")
    with torch.no_grad():
        quant_y = quant_gen(z)
        compare_traces(float_gen, quant_gen, z)

    compare_outputs(float_y, quant_y)

    print()
    print("Exporting to qonnx")
    z1 = sample_batch_hw(lut, alpha, scale, 1, rng)
    with torch.no_grad():
        y1 = unwrap_quant(quant_gen(z1)).detach().cpu().numpy().astype(np.float32)

    np.save(RUN_DIR / "ref_z.npy", z1.detach().cpu().numpy().astype(np.float32))
    np.save(RUN_DIR / "ref_y.npy", y1)
    print("saved reference", tuple(y1.shape), "z", tuple(z1.shape))

    export_qonnx(
        quant_gen.eval().cpu(),
        input_t=z1,
        export_path=str(RUN_DIR / "quant_gen.onnx"),
        opset_version=18,
    )
    layers = make_gen_spec(config.model.gen, config.model.z_dim, sum_latent=False)
    stamp_tconv_attrs(str(RUN_DIR / "quant_gen.onnx"), layers)

    print("wrote quant_gen.onnx")
    print()


if __name__ == "__main__":
    main()
