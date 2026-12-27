"""Markdown chunking along headings and sentences, never in the middle of a sentence."""

import re
from dataclasses import dataclass

MAX_TOKENS = 450
_HEADING = re.compile(r"(#{1,6})\s+(.+)")
_BLOCK_BREAK = re.compile(r"\n\s*\n|\n(?=\s*[-*] )")
# A full stop after these abbreviations does not end a sentence.
_SENTENCE_BREAK = re.compile(
    r"(?<=[.!?])(?<!\bPvt\.)(?<!\bLtd\.)(?<!\bRs\.)(?<!\bNo\.)\s+(?=[A-Z0-9\"'(])"
)


@dataclass(frozen=True)
class Chunk:
    section: str
    text: str


def count_tokens(text: str) -> int:
    return len(text.split())


def document_title(markdown: str) -> str:
    for line in markdown.splitlines():
        if (heading := _HEADING.fullmatch(line.strip())) and heading[1] == "#":
            return heading[2]
    raise ValueError("the document has no top-level heading")


def chunk_markdown(markdown: str, max_tokens: int = MAX_TOKENS) -> list[Chunk]:
    """Split a document into chunks, each within one section and at most max_tokens long."""
    return [
        Chunk(section, text)
        for section, body in _sections(markdown)
        for text in _merge(_sentences(body), max_tokens)
    ]


def _sections(markdown: str) -> list[tuple[str, str]]:
    """Return (heading path, body) pairs, for example "Payment terms > Advances"."""
    path: list[tuple[int, str]] = []
    sections: list[tuple[str, list[str]]] = []
    for line in markdown.splitlines():
        if heading := _HEADING.fullmatch(line.strip()):
            level = len(heading[1])
            path = [entry for entry in path if entry[0] < level] + [(level, heading[2])]
            sections.append((" > ".join(title for _, title in path), []))
        elif sections:
            sections[-1][1].append(line)
        elif line.strip():
            raise ValueError("the document has text before its first heading")
    joined = ((section, "\n".join(lines).strip()) for section, lines in sections)
    return [(section, body) for section, body in joined if body]


def _sentences(body: str) -> list[tuple[str, str]]:
    """Return (separator, sentence) pairs; the separator keeps paragraphs and lists apart."""
    result: list[tuple[str, str]] = []
    for block in _BLOCK_BREAK.split(body):
        for position, sentence in enumerate(_SENTENCE_BREAK.split(" ".join(block.split()))):
            if sentence:
                result.append((" " if position else "\n", sentence))
    return result


def _merge(sentences: list[tuple[str, str]], max_tokens: int) -> list[str]:
    chunks: list[str] = []
    size = 0
    for separator, sentence in sentences:
        tokens = count_tokens(sentence)
        if tokens > max_tokens:
            raise ValueError(f"a sentence of {tokens} tokens exceeds the limit of {max_tokens}")
        if chunks and size + tokens <= max_tokens:
            chunks[-1] += separator + sentence
            size += tokens
        else:
            chunks.append(sentence)
            size = tokens
    return chunks
