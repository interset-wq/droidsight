import unittest

from droidsight.ocr import _parse_tsv, join_ocr_tokens, png_size

HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
    "left\ttop\twidth\theight\tconf\ttext"
)


def _word_row(block, par, line, word, left, top, width, height, conf, text):
    return "\t".join(
        [
            "5",
            "1",
            str(block),
            str(par),
            str(line),
            str(word),
            str(left),
            str(top),
            str(width),
            str(height),
            str(conf),
            text,
        ]
    )


class OcrTest(unittest.TestCase):
    def test_join_ocr_tokens_keeps_cjk_compact_and_latin_spaced(self):
        self.assertEqual(join_ocr_tokens(["说", "明"]), "说明")
        self.assertEqual(
            join_ocr_tokens(["interview", "/", "agents"]), "interview/agents"
        )
        self.assertEqual(
            join_ocr_tokens(["Exit", "full", "screen"]), "Exit full screen"
        )
        self.assertEqual(join_ocr_tokens(["说明", "。"]), "说明。")

    def test_parse_tsv_groups_words_into_lines_and_filters_low_conf(self):
        rows = [
            HEADER,
            # line-level rows (level 4) must be ignored
            "4\t1\t1\t1\t1\t0\t0\t0\t10\t10\t90\tline",
            _word_row(1, 1, 1, 1, 100, 200, 80, 40, 90, "Exit"),
            _word_row(1, 1, 1, 2, 185, 200, 80, 40, 88, "screen"),
            # second line has only a low-confidence word and must vanish
            _word_row(1, 1, 2, 1, 100, 300, 60, 40, 10, "noise"),
        ]
        lines = _parse_tsv("\n".join(rows), min_confidence=30)
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertEqual(line.text, "Exit screen")
        self.assertEqual((line.bounds.left, line.bounds.top), (100, 200))
        self.assertEqual((line.bounds.right, line.bounds.bottom), (265, 240))
        self.assertAlmostEqual(line.confidence, 89.0)

    def test_parse_tsv_empty_returns_no_lines(self):
        self.assertEqual(_parse_tsv("", min_confidence=30), [])
        self.assertEqual(_parse_tsv(HEADER, min_confidence=30), [])

    def test_png_size_reads_header(self):
        data = bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        )
        self.assertEqual(png_size(data), (1, 1))
        with self.assertRaises(ValueError):
            png_size(b"not png")


if __name__ == "__main__":
    unittest.main()
