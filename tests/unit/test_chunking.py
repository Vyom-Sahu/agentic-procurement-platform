import pytest

from procurement.rag.chunking import MAX_TOKENS, chunk_markdown, count_tokens, document_title


def test_long_paragraph_is_split_only_between_sentences() -> None:
    sentences = [f"Sentence {number} has exactly eight plain words here." for number in range(250)]
    chunks = chunk_markdown(f"# Title\n\n## Long\n\n{' '.join(sentences)}")
    assert sum(count_tokens(chunk.text) for chunk in chunks) == 2000
    assert len(chunks) == 5
    assert all(count_tokens(chunk.text) <= MAX_TOKENS for chunk in chunks)
    assert {chunk.section for chunk in chunks} == {"Title > Long"}
    assert " ".join(chunk.text for chunk in chunks) == " ".join(sentences)
    assert all(chunk.text.startswith("Sentence") and chunk.text[-1] == "." for chunk in chunks)


def test_sections_carry_their_heading_path() -> None:
    markdown = "# A\n\nIntro.\n\n## B\n\nOne.\n\n### C\n\nTwo.\n\n## D\n\n- x\n- y\n\n## Empty\n"
    assert document_title(markdown) == "A"
    assert [(chunk.section, chunk.text) for chunk in chunk_markdown(markdown)] == [
        ("A", "Intro."),
        ("A > B", "One."),
        ("A > B > C", "Two."),
        ("A > D", "- x\n- y"),
    ]


def test_company_suffixes_do_not_end_a_sentence() -> None:
    text = "Zentavo Compute Pvt. Ltd. Pune delivers on time. It is preferred."
    chunks = chunk_markdown(f"# T\n\n{text}", max_tokens=9)
    assert [chunk.text for chunk in chunks] == [
        "Zentavo Compute Pvt. Ltd. Pune delivers on time.",
        "It is preferred.",
    ]


@pytest.mark.parametrize("markdown", ["# T\n\n" + "word " * 451, "no heading at all"])
def test_unusable_documents_are_refused(markdown: str) -> None:
    with pytest.raises(ValueError, match=r"exceeds the limit|before its first heading"):
        chunk_markdown(markdown)
