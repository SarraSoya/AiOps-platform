from __future__ import annotations

from dataclasses import dataclass


class GroundingError(ValueError):
    pass


@dataclass(frozen=True)
class GroundedAnswer:
    answer: str
    citation_ids: tuple[str, ...]


def validate_grounded_answer(
    answer: GroundedAnswer, allowed_chunk_ids: set[str]
) -> GroundedAnswer:
    if not answer.answer.strip():
        raise GroundingError("answer must not be empty")
    if not answer.citation_ids:
        raise GroundingError("a grounded answer requires at least one citation")
    unknown = set(answer.citation_ids) - allowed_chunk_ids
    if unknown:
        raise GroundingError(f"answer cited chunks outside supplied context: {sorted(unknown)}")
    return answer


def mock_generate(question: str, chunks: list[dict[str, object]]) -> GroundedAnswer:
    del question
    if not chunks:
        raise GroundingError("insufficient evidence; no chunks were retrieved")
    selected = chunks[:2]
    summaries: list[str] = []
    citations: list[str] = []
    for chunk in selected:
        content = " ".join(str(chunk["content"]).split())
        first_sentence = content.split(". ", 1)[0].strip()
        summaries.append(first_sentence.rstrip(".") + ".")
        citations.append(str(chunk["id"]))
    result = GroundedAnswer(
        answer=" ".join(summaries), citation_ids=tuple(citations)
    )
    return validate_grounded_answer(result, {str(item["id"]) for item in chunks})

