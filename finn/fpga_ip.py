from pathlib import Path

from finn.transformation.fpgadataflow.create_stitched_ip import CreateStitchedIP
from finn.transformation.fpgadataflow.hlssynth_ip import HLSSynthIP
from finn.transformation.fpgadataflow.insert_dwc import InsertDWC
from finn.transformation.fpgadataflow.insert_fifo import InsertFIFO
from finn.transformation.fpgadataflow.prepare_ip import PrepareIP
from finn.transformation.fpgadataflow.specialize_layers import SpecializeLayers
from finn.transformation.fpgadataflow.transpose_decomposition import (
    InferInnerOuterShuffles,
    ShuffleDecomposition,
)
from finn.transformation.streamline.round_thresholds import RoundAndClipThresholds
from qonnx.core.modelwrapper import ModelWrapper
from qonnx.transformation.general import GiveUniqueNodeNames

PART = "xc7k325tffg676-2"
CLK_NS = 10.0
ROOT = Path("/workspace/kaem-hls/data/kaem_celeb_a")

m = ModelWrapper(str(ROOT / "quant_gen_partition.onnx"))

print("in", m.get_tensor_shape(m.graph.input[0].name))
print("out", m.get_tensor_shape(m.graph.output[0].name))
print([n.op_type for n in m.graph.node])

m = m.transform(RoundAndClipThresholds())
m = m.transform(SpecializeLayers(PART))
m = m.transform(GiveUniqueNodeNames())
m = m.transform(ShuffleDecomposition())
m = m.transform(InferInnerOuterShuffles())
m = m.transform(SpecializeLayers(PART))
m = m.transform(GiveUniqueNodeNames())
m = m.transform(InsertDWC())
m = m.transform(InsertFIFO(create_shallow_fifos=True))
m = m.transform(SpecializeLayers(PART))
m = m.transform(GiveUniqueNodeNames())

print("head", [n.op_type for n in m.graph.node[:6]])
print("nodes", [n.op_type for n in m.graph.node])

m = m.transform(PrepareIP(PART, CLK_NS))
m = m.transform(HLSSynthIP())
m = m.transform(CreateStitchedIP(PART, CLK_NS, ip_name="kaem_gen"))

m.save(str(ROOT / "quant_gen_stitched.onnx"))
print("stitch project", m.get_metadata_prop("vivado_stitch_proj"))
