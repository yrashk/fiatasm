"""NVIDIA Tile IR record fixtures for the generated-ISA differential gate.

Bytes come from the public 13.1 versioning fixtures and cuda-tile-translate
at NVIDIA/cuda-tile 5c968ec85981ef5d2786eb2e75109d8f4d26cdc7, using its
operationsTest, optionalFieldsTest, attrsTest, view, unicast and multimem
round trips and small single-family probes. These are wire bytes, including
count/flag fields, with table indices left as emitted by NVIDIA.
"""

# Minor version, Fiat opcode and operands, expected record bytes.
RECORDS = (
    (1, 'constant 2, 0', '10 02 00'),
    (1, 'continue [(17)]', '11 00 01 11'),
    (1, 'extract 5, 0, [(1)]', '26 01 05 02 00 01'),
    (1, 'loop [(10)], [(12)]', '41 01 0a 01 0c 01'),
    (1, 'make_tensor_view 5, 3, [], []', '43 01 05 03 00 00'),
    (1, 'print_tko 1, []', '55 00 01 00'),
    (1, 'return []', '5c 00 00'),
    (1, 'load_ptr_tko 1, 12, 0, -1, [], 0, 1, 2, 3', '3d 01 0c 1c 00 00 01 02 03'),
    (1, 'load_view_tko 10, 11, 0, -1, [], [], 8, [(9) (10)], -1', '3e 02 0a 0b 00 00 08 02 09 0a'),
    (5, 'alloca 2, 64, 128, 0', '71 02 00 40 80 01'),
    (5, 'alloca 2, 4, 16, 1', '71 02 01 04 10'),
    (5, 'assume 9, 0, div_by, 32', '06 09 08 20 00 00'),
    (5, 'assume 9, 2, same_elements, []', '06 09 09 00 02'),
    (5, 'assume 9, 2, bounded, 3, 0, 42', '06 09 0c 03 00 54 02'),
    (5, 'assume 9, 2, bounded, 1, -4, 0', '06 09 0c 01 07 02'),
    (5, 'atan2 4, 0, 1', '6e 04 00 01'),
    (5, 'atomic_castko 6, 12, 1, 1, 1, 2, 3, -1, -1', '07 06 0c 00 01 01 01 02 03'),
    (5, 'atomic_rmwtko 6, 12, 1, 1, 3, 1, 3, -1, 9', '08 06 0c 02 01 01 03 01 03 09'),
    (5, 'atomic_red_view_tko 8, 1, 1, 3, [(0) (0)], 2, [(4) (4)], 3, -1',
     '75 01 08 00 01 01 03 02 00 00 02 02 04 04 03'),
    (5, 'break [(2)]', '0a 00 01 02'),
    (5, 'exp 1, 4, 0', '17 01 04 00'),
    (5, 'for [(1)], 1, 2, 3, [(0)], 0', '29 01 01 00 04 01 02 03 00 01'),
    (5, 'fpow_i 1, 0, 1', '79 01 00 01'),
    (5, 'fto_f 7, 7, 0', '2a 07 07 00'),
    (5, 'fto_i 3, 1, 6, 0, 0', '2b 03 00 01 06 00'),
    (5, 'gdc_launch_dependents_tko 12, -1', '77 0c 00'),
    (5, 'gdc_wait_tko 12, 7', '78 0c 01 07'),
    (5, 'get_global 11, 15', '2c 0b 0f'),
    (5, 'get_index_space_shape [(6) (6)], 3', '2d 02 06 06 03'),
    (5, 'get_tensor_shape [(6) (6)], 2', '2f 02 06 06 02'),
    (5, 'if [(1)], 0', '32 01 01 00 02'),
    (5, 'insert 7, 2, 5, [(1)]', '76 01 07 03 02 05 01'),
    (5, 'join_tokens 29, [(0) (1)]', '3c 01 1d 02 00 01'),
    (5, 'load_view_tko 8, 9, 0, -1, [], [(0)], 2, [(3)], -1', '3e 02 08 09 00 00 01 00 02 01 03'),
    (5, 'make_gather_scatter_view 5, 1', '73 05 01'),
    (5, 'make_strided_view 5, 1', '74 05 01'),
    (5, 'memory_fence_alias_tko 12, 6', '7a 0c 06'),
    (5, 'mma_f 10, 0, 0, 0, 1', '49 0a 00 00 00 01'),
    (5, 'mma_fscaled 12, 0, 1, 2, 3, 4', '72 0c 00 01 02 03 04'),
    (5, 'multimem_load_reduce_view_tko 7, 8, 2, 2, 2, [(0) (1)], 2, [(3) (3)], 6',
     '7b 02 07 08 03 02 02 02 02 00 01 02 02 03 03 06'),
    (5, 'multimem_reduce_view_tko 8, 1, 1, 0, [(1) (1)], 2, 4, [(3) (3)], 8',
     '7c 01 08 01 01 01 00 02 01 01 02 04 02 03 03 08'),
    (5, 'multimem_store_view_tko 8, 1, 1, [(1) (0)], 2, 7, [(3) (3)], 17',
     '7d 01 08 03 01 01 02 01 00 02 07 02 03 03 11'),
    (5, 'pack 32, 0', '6f 20 00'),
    (5, 'permute 17, 2, [(2) (0) (1)]', '53 11 03 02 00 00 00 00 00 00 00 01 00 00 00 02'),
    (5, 'print_tko 8, 2, [(4)], 7', '55 01 08 01 02 01 04 07'),
    (5, 'reduce [(1)], 0, [(2) (0) (0)], [(3)]', '58 01 01 00 01 02 00 00 01 03 01'),
    (5, 'scan [(7)], 0, 1, [(2) (0) (0)], [(3)]', '5e 01 07 00 01 01 02 00 00 01 03 01'),
    (5, 'store_ptr_tko 29, 0, -1, [], 0, 6, -1, 5', '65 1d 08 00 00 06 05'),
    (5, 'store_view_tko 9, 0, -1, [], [(0)], 3, 2, [(4)], -1', '66 01 09 00 00 01 00 03 02 01 04'),
    (5, 'tan_h 1, 5, 0', '6a 01 05 00'),
    (5, 'unpack 34, 0', '70 22 00'),
    (5, 'yield [(1)]', '6d 00 01 01'),
    (5, 'neg_i 1, 1, 0', '50 01 01 00'),
)

# A valid SIMT module with an extern declaration and fragment implementation.
# Function #2 reshapes and broadcasts its scalar argument, then calls #0.
PREVIEW_TYPES = (
    '07', '0d 00 01 20 00 00 00 00 00 00 00', '10 01 01 01 01',
    'd2 01 d8 01 01 d1 01 02 01 01 00 00 00 00 00 00 00 00 00 d9 01 01 d1 01 02 01 '
    'd1 01 02 d9 01 03 d1 01 02 d1 01 40 d1 01 02 03 d1 01 00 d1 01 02 d1 01 00 d1 01 02',
    '10 01 03 00', '0d 00 00', '10 01 05 00', '0d 00 01 01 00 00 00 00 00 00 00',
)
PREVIEW_STRINGS = (b'identity', b'implementation', b'preview_kernel', b'cuda_tile.preview$access')
PREVIEW_RECORDS = (
    'tileir.preview.func 0, 2, 1, 0, [(6) (1) (10) (1) (3) (223) (1) (2)], [], []',
    'tileir.preview.extern_impl 1, 4, 1, 0, 0, [], [], [(1) (10) (1) (3) (223) (1) (2)], '
    '[(0)], [], [], [], [], []',
    'tileir.entry 2, 6, 0, 0, preview_end - preview_body',
    'preview_body:',
    'tileir.reshape 7, 0',
    'tileir.broadcast 1, 1',
    'tileir.preview.call [(1)], 0, [(2)], 0, [], [], []',
    'tileir.return []',
    'preview_end:',
)
PREVIEW_FUNCTIONS = (
    '03 00 02 01 00 06 01 0a 01 03 df 01 02 00 06 00 01 04 05 00 0c 01 00 04 01 0a 01 '
    '03 df 01 02 00 01 00 00 02 06 02 00 0b 00 06 00 13 5b 07 00 0b 01 01 82 80 01 '
    '01 01 00 00 00 01 02 5c 00 00'
)


def blob(encoded):
    return '[' + ' '.join(f'({byte})' for byte in bytes.fromhex(encoded)) + ']'


# Larger metadata forms from NVIDIA's preview_ops.mlir with --preview=simt.
PREVIEW_ATTRIBUTES = (
    ('tileir.preview.func 1, 4, 1, 0, ' + blob('06 01 0a 01 12 df 01 02') + ', [], '
     + blob('06 01 e2 01 11 18'), '01 04 01 00 06 01 0a 01 12 df 01 02 00 06 01 e2 01 11 18'),
    ('tileir.preview.extern_impl 0, 2, 1, 0, 1, ' + ', '.join(map(blob, (
        '01 e2 01 11 18', '01 d2 01 11', '01 0a 01 12 df 01 02', '00',
        'd3 01 d2 01 11 d1 01 08 d1 01 80 02', '01 05 13', '01 14 05 15', '03', '',
    ))), '00 02 05 00 df 03 00 01 01 e2 01 11 18 01 d2 01 11 02 01 0a 01 12 df 01 02 00 '
         'd3 01 d2 01 11 d1 01 08 d1 01 80 02 01 05 13 01 14 05 15 03 01 00 00'),
    ('tileir.preview.call [(25) (17)], 1, [(1) (0)], 1, ' + blob('d1 01 80 02') + ', [], []',
     '82 80 01 02 19 11 00 01 01 d1 01 80 02 02 01 00'),
)
