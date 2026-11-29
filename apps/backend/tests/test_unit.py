from __future__ import annotations

import math
import unittest

from agentops.db import chunk_text
from agentops.embeddings import DIMENSIONS, embed
from agentops.grounding import GroundedAnswer, GroundingError, validate_grounded_answer


class EmbeddingTests(unittest.TestCase):
    def test_embedding_is_deterministic_and_normalized(self) -> None:
        first = embed("AgentOps retrieves grounded evidence")
        second = embed("AgentOps retrieves grounded evidence")
        self.assertEqual(first, second)
        self.assertEqual(len(first), DIMENSIONS)
        self.assertAlmostEqual(math.sqrt(sum(value * value for value in first)), 1.0)

    def test_chunks_overlap_without_empty_values(self) -> None:
        chunks = chunk_text("word " * 600, target_chars=200, overlap_chars=20)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all(chunk.strip() for chunk in chunks))


class GroundingTests(unittest.TestCase):
    def test_unknown_citation_is_rejected(self) -> None:
        with self.assertRaises(GroundingError):
            validate_grounded_answer(
                GroundedAnswer("unsupported", ("missing",)), {"known"}
            )

    def test_supplied_citation_is_accepted(self) -> None:
        value = GroundedAnswer("supported", ("known",))
        self.assertEqual(validate_grounded_answer(value, {"known"}), value)


if __name__ == "__main__":
    unittest.main()

