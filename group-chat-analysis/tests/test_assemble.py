"""Regression tests for capture-page assembly into normalized records."""

from __future__ import annotations

import unittest

from src.normalize.assemble import BatchAssemblyError, assemble_capture_pages


def block(index: int, text: str, y: float, height: float, *, x: float = 0.04, width: float = 0.12) -> dict:
    return {
        "block_index": index,
        "text": text,
        "bbox": {"x": x, "y": y, "width": width, "height": height},
        "confidence": 1.0,
    }


def capture_page(index: int, lines: list[tuple[str, float, float]], *, group: str = "group-a") -> dict:
    return {
        "schema_version": "2",
        "visual_fingerprint": "dhash512:" + f"{index:0128x}",
        "batch_id": "batch-1",
        "group_key": group,
        "group_display": "测试群",
        "page_index": index,
        "captured_at": f"2026-01-01T00:00:0{index}Z",
        "source": "qq_history_window_ocr",
        "window": {
            "title": "测试群",
            "frame_points": {"x": 0, "y": 0, "width": 1000, "height": 700},
            "capture_size_pixels": {"width": 1000, "height": 700},
        },
        "content_region": {"x": 0, "y": 0.10, "width": 0.92, "height": 0.75},
        "blocks": [
            block(block_index, text, y, height)
            for block_index, (text, y, height) in enumerate(lines)
        ],
    }


def message_lines(sender: str, time: str, body: str, header_y: float, body_y: float) -> list[tuple[str, float, float]]:
    return [
        (f"{sender} {time}", header_y, 0.014),
        (body, body_y, 0.022),
    ]


class BatchAssemblyTests(unittest.TestCase):
    def test_one_line_mode_joins_edge_text_and_keeps_both_sources(self) -> None:
        newer = capture_page(0, [
            ("甲 09:03", 0.78, 0.014), ("新发言", 0.74, 0.022),
            ("乙 09:02", 0.17, 0.014), ("发言开头", 0.135, 0.022), ("两屏共有的行", 0.103, 0.022),
        ])
        older = capture_page(1, [
            ("两屏共有的行", 0.81, 0.022), ("发言结尾", 0.777, 0.022),
            ("丙 09:01", 0.6, 0.014), ("旧发言", 0.56, 0.022),
        ])

        result = assemble_capture_pages([newer, older], one_line=True)

        self.assertEqual([r["content_text"] for r in result.records],
                         ["旧发言", "发言开头\n两屏共有的行\n发言结尾", "新发言"])
        self.assertEqual([r["page_index"] for r in result.records[1]["capture_refs"]], [0, 1])
        self.assertEqual(result.unresolved_fragments, ())

    def test_one_line_mode_keeps_unconfirmed_edges_in_the_fragment_report(self) -> None:
        newer = capture_page(0, message_lines("甲", "09:03", "新发言", 0.78, 0.74)
                             + [("乙 09:02", 0.13, 0.014)])
        older = capture_page(1, [("无法确认发言人", 0.81, 0.022)]
                             + message_lines("丙", "09:01", "旧发言", 0.6, 0.56))

        result = assemble_capture_pages([newer, older], one_line=True)

        self.assertEqual([r["content_text"] for r in result.records], ["旧发言", "新发言"])
        self.assertEqual([f.kind for f in result.unresolved_fragments], ["header_only", "top"])

    def test_one_line_mode_deduplicates_only_exact_message_keys(self) -> None:
        newer = capture_page(0, message_lines("甲", "09:03", "同一个结论", 0.78, 0.74)
                             + message_lines("甲", "09:03", "同一个结论。", 0.65, 0.61))
        older = capture_page(1, message_lines("甲", "09:03", "同一个结论", 0.78, 0.74)
                             + message_lines("乙", "09:02", "旧发言", 0.6, 0.56))

        result = assemble_capture_pages([newer, older], one_line=True)

        self.assertEqual([r["content_text"] for r in result.records], ["旧发言", "同一个结论", "同一个结论。"])
        self.assertEqual(result.overlap_count, 1)
        self.assertEqual([r["page_index"] for r in result.records[1]["capture_refs"]], [1, 0])

    def test_reverses_pages_and_removes_two_message_overlap(self) -> None:
        newest = capture_page(
            0,
            message_lines("甲", "09:03", "C", 0.78, 0.74)
            + message_lines("乙", "09:02", "B-long-anchor", 0.60, 0.56)
            + message_lines("丙", "09:01", "A-long-anchor", 0.42, 0.38),
        )
        older = capture_page(
            1,
            message_lines("乙", "09:02", "B-long-anchor", 0.78, 0.74)
            + message_lines("丙", "09:01", "A-long-anchor", 0.60, 0.56)
            + message_lines("丁", "09:00", "X", 0.42, 0.38),
        )

        result = assemble_capture_pages([newest, older])

        self.assertEqual(
            [record["content_text"] for record in result.records],
            ["X", "A-long-anchor", "B-long-anchor", "C"],
        )
        self.assertEqual([record["sequence"] for record in result.records], [0, 1, 2, 3])
        self.assertEqual(result.overlap_count, 2)

    def test_structured_bottom_fragment_can_anchor_overlap_without_being_lost(self) -> None:
        newest = capture_page(
            0,
            message_lines("甲", "09:03", "C", 0.78, 0.74)
            + message_lines("乙", "09:02", "B-long-anchor", 0.46, 0.42)
            + message_lines("丙", "09:01", "A-long-anchor", 0.15, 0.105),
        )
        older = capture_page(
            1,
            message_lines("乙", "09:02", "B-long-anchor", 0.78, 0.74)
            + message_lines("丙", "09:01", "A-long-anchor", 0.60, 0.56)
            + message_lines("丁", "09:00", "X", 0.42, 0.38),
        )

        result = assemble_capture_pages([newest, older])

        self.assertEqual(
            [record["content_text"] for record in result.records],
            ["X", "A-long-anchor", "B-long-anchor", "C"],
        )
        self.assertEqual(result.overlap_count, 2)

    def test_unresolved_visible_top_fragment_is_preserved_as_text(self) -> None:
        newest = capture_page(
            0,
            [("损坏的头部", 0.81, 0.014), ("仍然可见的正文", 0.77, 0.022)]
            + message_lines("甲", "09:01", "完整消息", 0.60, 0.56),
        )

        result = assemble_capture_pages([newest])

        self.assertEqual(len(result.records), 2)
        self.assertIn("仍然可见的正文", result.records[-1]["content_text"])
        self.assertIsNone(result.records[-1]["sender_display"])

    def test_long_image_keeps_neighbouring_chat_and_excludes_small_image_text(self) -> None:
        before = capture_page(0, message_lines("甲", "09:03", "图前", 0.70, 0.66))
        empty = capture_page(1, [("2026/01/01", 0.82, 0.014)])
        empty["blocks"][0]["bbox"]["x"] = 0.01
        image = capture_page(2, [(f"图内文字{i}", 0.70 - i * 0.018, 0.011) for i in range(4)])
        for item in image["blocks"]:
            item["confidence"] = 0.3
        image["blocks"].append(block(4, "2026/01/01", 0.82, 0.014, x=0.01))
        after = capture_page(3, message_lines("乙", "09:00", "图后", 0.70, 0.66))
        records = assemble_capture_pages([before, empty, image, after]).records
        self.assertEqual([r["message_type"] for r in records], ["text", "unknown", "text"])
        self.assertEqual((records[0]["content_text"], records[-1]["content_text"]), ("图后", "图前"))
        self.assertIsNone(records[1]["sender_display"])
        self.assertEqual(records[0]["message_date"], "2026-01-01")
        self.assertNotIn("图内文字", records[1]["content_text"])

        # A capture starting inside the image has the same local font reference.
        self.assertEqual(assemble_capture_pages([image, after]).records[-1]["message_type"], "unknown")

        # Low confidence alone cannot suppress ordinary-sized anonymous text.
        for item in image["blocks"][:-1]:
            item["bbox"]["height"] = 0.022
        records = assemble_capture_pages([before, empty, image, after]).records
        self.assertIn("图内文字", records[1]["content_text"])
        self.assertEqual(records[1]["message_type"], "text")

    def test_group_page_indices_may_start_after_zero_but_must_stay_contiguous(self) -> None:
        first = capture_page(3, message_lines("甲", "09:01", "正文A", 0.60, 0.56))
        second = capture_page(4, message_lines("乙", "09:00", "正文B", 0.60, 0.56))
        result = assemble_capture_pages([first, second])
        self.assertTrue(result.records)

        gap = capture_page(5, message_lines("丙", "08:59", "正文C", 0.60, 0.56))
        with self.assertRaises(BatchAssemblyError):
            assemble_capture_pages([first, gap])

    def test_rejects_mixed_groups(self) -> None:
        first = capture_page(0, message_lines("甲", "09:01", "正文A", 0.60, 0.56))
        second = capture_page(1, message_lines("乙", "09:00", "正文B", 0.60, 0.56), group="group-b")
        with self.assertRaises(BatchAssemblyError):
            assemble_capture_pages([first, second])


if __name__ == "__main__":
    unittest.main()
