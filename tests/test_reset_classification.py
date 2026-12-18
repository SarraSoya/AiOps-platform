from __future__ import annotations

import unittest

from tools.reset_test_operations import TEST_DOCUMENT_KEY, TEST_TITLE


class ResetClassificationTests(unittest.TestCase):
    def test_known_test_document_keys_are_selected(self) -> None:
        for key in (
            "lease-123",
            "integration-123",
            "phase1-acceptance-fixed-key",
            "command-center-demo",
            "final-acceptance-123",
        ):
            self.assertIsNotNone(TEST_DOCUMENT_KEY.search(key))

    def test_unclassified_document_key_is_preserved(self) -> None:
        self.assertIsNone(
            TEST_DOCUMENT_KEY.search("AgentOps Recovery Policy.txt-408-1796119131473")
        )

    def test_known_test_incident_titles_are_selected(self) -> None:
        for title in (
            "live inference acceptance",
            "checkpoint-test",
            "memory-retrieval-test",
            "phase3-test-123",
            "agentops-observed-error-rate",
        ):
            self.assertIsNotNone(TEST_TITLE.search(title))


if __name__ == "__main__":
    unittest.main()
