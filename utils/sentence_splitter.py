SENTENCE_ENDINGS = (".", "?", "!", "।")


def split_ready_sentences(buffer: str) -> tuple[list[str], str]:
    sentences: list[str] = []
    current = buffer

    while True:
        index = find_sentence_boundary(current)
        if index == -1:
            break
        sentence = current[: index + 1].strip()
        if sentence:
            sentences.append(sentence)
        current = current[index + 1 :].lstrip()

    return sentences, current


def find_sentence_boundary(text: str) -> int:
    for idx, char in enumerate(text):
        if char in SENTENCE_ENDINGS:
            return idx
    return -1
