"""Exercise traced instructions in a Vulkan 1.1 compute shader on a CPU ICD."""
import functools
from pathlib import Path
import struct
import subprocess
import tempfile

# IDs 20 and 21 hold the two operands. ID 22 receives the tested result.
# A separate invocation owns each triple of 32-bit buffer elements.
SHADER = """
OpCapability Shader
OpMemoryModel Logical GLSL450
OpEntryPoint GLCompute %main "main" %gid
OpExecutionMode %main LocalSize 1 1 1
OpDecorate %gid BuiltIn GlobalInvocationId
OpDecorate %array ArrayStride 4
OpDecorate %block Block
OpMemberDecorate %block 0 Offset 0
OpDecorate %buffer DescriptorSet 0
OpDecorate %buffer Binding 0
%void = OpTypeVoid
%fn = OpTypeFunction %void
%1 = OpTypeInt 32 0
%2 = OpTypeBool
%3 = OpTypeFloat 32
%pair = OpTypeVector %1 2
%27 = OpConstant %1 7
%28 = OpConstant %1 13
%zero = OpConstant %1 0
%one = OpConstant %1 1
%two = OpConstant %1 2
%three = OpConstant %1 3
%vec = OpTypeVector %1 3
%input = OpTypePointer Input %vec
%gid = OpVariable %input Input
%array = OpTypeRuntimeArray %1
%block = OpTypeStruct %array
%ptr = OpTypePointer StorageBuffer %block
%buffer = OpVariable %ptr StorageBuffer
%word = OpTypePointer StorageBuffer %1
%main = OpFunction %void None %fn
%entry = OpLabel
%idx = OpLoad %vec %gid
%i = OpCompositeExtract %1 %idx 0
%x = OpIMul %1 %i %three
%y = OpIAdd %1 %x %one
%z = OpIAdd %1 %x %two
%a = OpAccessChain %word %buffer %zero %x
%b = OpAccessChain %word %buffer %zero %y
%c = OpAccessChain %word %buffer %zero %z
%20 = OpLoad %1 %a
%21 = OpLoad %1 %b
%23 = OpINotEqual %2 %20 %zero
%24 = OpINotEqual %2 %21 %zero
%25 = OpConvertUToF %3 %20
%26 = OpConvertUToF %3 %21
%29 = OpCompositeConstruct %pair %20 %21
%30 = OpBitwiseAnd %1 %21 %one
%22 = OpIAdd %1 %20 %21
OUTPUT
OpReturn
OpFunctionEnd
"""


@functools.lru_cache(maxsize=3)
def template(result_type):
    output = ('%value = OpSelect %1 %22 %one %zero\nOpStore %c %value'
              if result_type == 2 else 'OpStore %c %22')
    if result_type == 3:
        output = '%value = OpBitcast %1 %22\nOpStore %c %value'
    return subprocess.run(['spirv-as','--target-env','vulkan1.1','--preserve-numeric-ids','-o','-','-'],
                          input=SHADER.replace('OUTPUT',output).encode(), stdout=subprocess.PIPE,
                          check=True).stdout


def execute(code,rows):
    marker = struct.pack('<5I', (5<<16)|128, 1,22,20,21)
    shader = template(struct.unpack_from('<I',code,4)[0])
    if shader.count(marker) != 1:
        raise ValueError('SPIR-V fixture must have exactly one insertion point')
    data = b''.join(struct.pack('<III',a,b,0xa5a5a5a5) for a,b in rows)
    with tempfile.TemporaryDirectory() as td:
        path = Path(td)/'check.spv'
        path.write_bytes(shader.replace(marker,code))
        subprocess.run(['spirv-val','--target-env','vulkan1.1',path],check=True)
        runner = Path(__file__).resolve().parents[1]/'build/property_vulkan'
        out = subprocess.run([runner,path],input=data,stdout=subprocess.PIPE,timeout=15,check=True).stdout
    if len(out) != len(data):
        raise ValueError('incomplete Vulkan result')
    return [(code,dict(a0=a,b0=b,d0=d)) for a,b,d in struct.iter_unpack('<III',out)]
