"""Check the Wasm spike's integer reader against Core 2.0 §5.2.2."""

import unittest

from wasm_compile import read_sleb, read_uleb


class WasmIntegers(unittest.TestCase):
    def test_valid(self):
        # Redundant sign/zero extension within ceil(N / 7) bytes is legal.
        for read, raw, expected in (
            (read_uleb, "8080808000", 0),
            (read_uleb, "ffffffff0f", 0xffffffff),
            (read_sleb, "ffffffff7f", -1),
            (read_sleb, "8080808078", -(1 << 31)),
            (read_sleb, "ffffffff07", (1 << 31) - 1),
            (self.s64, "8080808080808080807f", -(1 << 63)),
            (self.s64, "ffffffffffffffffff00", (1 << 63) - 1),
        ):
            with self.subTest(raw=raw):
                data = bytes.fromhex(raw)
                self.assertEqual(read(b'X' + data + b'Y', 1), (expected, len(data) + 1))

    @staticmethod
    def s64(data, pos):
        return read_sleb(data, pos, 64)

    def test_malformed(self):
        for read, raw in (
            (read_uleb, "80"),
            (read_sleb, ""),
            (read_uleb, "8080808010"),
            (read_uleb, "808080808000"),
            (read_sleb, "8080808008"),
            (read_sleb, "ffffffff77"),
            (read_sleb, "ffffffffff7f"),
            (self.s64, "80808080808080808001"),
            (self.s64, "ffffffffffffffffff7e"),
            (self.s64, "8080808080808080808000"),
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                read(bytes.fromhex(raw), 0)


if __name__ == '__main__':
    unittest.main()
