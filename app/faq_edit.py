"""/faq: add, edit and remove questions in the "Frequently asked questions" section.

On the page each question is an h3 heading followed by its answer paragraph(s). Every change
is an exact text swap (page_edit.SnippetChange), so it is checked before saving and /undo can
reverse it.
"""
import difflib
import html
import re
from dataclasses import dataclass

from .page_edit import PARA_RE, PageEditError, SnippetChange, para_block, split_paragraphs, to_text

H3_RE = re.compile(r'(\s*)(<!-- wp:heading \{"level":3\} -->\s*<h3[^>]*>(.*?)</h3>\s*<!-- /wp:heading -->)',
                   re.S)
FAQ_HEADING_RE = re.compile(r'<!-- wp:heading \{[^}]*"anchor":"faq"[^}]*\} -->.*?<!-- /wp:heading -->', re.S)

ADD_HELP = ("Send the question on the first line and the answer below it. Example:\n\n"
            "Is there parking nearby?\nYes, there is a parking garage 200 metres away.")
EDIT_HELP = ("Copy the text above, change it, and send it back.\n"
             "First line = the question, the lines below = the answer.")


@dataclass
class QA:
    number: int
    question: str
    answer: list[str]   # paragraphs, plain text
    block: str          # heading + answer paragraphs, exactly as on the page
    prev: str           # the exact block right before it (previous question or the FAQ heading)
    with_prev: str      # prev + whitespace + block

    def text(self) -> str:
        return self.question + "\n" + "\n\n".join(self.answer)


@dataclass
class Faq:
    heading: str
    items: list[QA]
    sep: str = "\n\n"


def parse_faq(raw: str) -> Faq:
    heading = FAQ_HEADING_RE.search(raw)
    if not heading:
        raise PageEditError("I can't find the FAQ section on the home page.")
    faq = Faq(heading=heading.group(0), items=[])
    prev_start, pos = heading.start(), heading.end()
    while h := H3_RE.match(raw, pos):
        if not faq.items:
            faq.sep = h.group(1) or "\n\n"
        start, end, answer = h.start(2), h.end(), []
        while p := PARA_RE.match(raw, end):
            answer.append(to_text(p.group(3)))
            end = p.end()
        faq.items.append(QA(number=len(faq.items) + 1, question=to_text(h.group(3)), answer=answer,
                            block=raw[start:end], prev=raw[prev_start:h.start()],
                            with_prev=raw[prev_start:end]))
        prev_start, pos = start, end
    return faq


def show(faq: Faq) -> str:
    if not faq.items:
        return "(no questions yet)"
    return "\n\n".join(f"{q.number}. {q.question}\n   {' '.join(q.answer)}" for q in faq.items)


def qa_block(question: str, answer: list[str], sep: str, old: QA | None = None) -> str:
    h3 = ('<!-- wp:heading {"level":3} -->\n<h3 class="wp-block-heading">'
          f"{html.escape(question, quote=False)}</h3>\n<!-- /wp:heading -->")
    if old and old.question == question:   # unchanged parts keep their exact HTML
        h3 = H3_RE.match(old.block).group(2)
    kept = {}
    if old:
        for p in PARA_RE.finditer(old.block):
            kept[to_text(p.group(3))] = p.group(2)
    return h3 + "".join(sep + (kept.get(a) or para_block(a)) for a in answer)


def parse_qa(text: str) -> tuple[str, list[str]]:
    first, _, rest = text.strip().partition("\n")
    question = " ".join(first.split())
    if not 3 <= len(question) <= 200:
        raise PageEditError("The question must be 3–200 characters, on the first line.")
    if not rest.strip():
        raise PageEditError("Please write the answer on the next line(s), below the question.")
    return question, split_paragraphs(rest)


def find(faq: Faq, text: str) -> QA:
    text = text.strip().rstrip(".").lower()
    if text.isdigit():
        n = int(text)
        if 1 <= n <= len(faq.items):
            return faq.items[n - 1]
        raise PageEditError(f"There is no question number {n}. Send /faq to see the list.")
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731 - "wifi" finds "Wi-Fi"
    matches = [q for q in faq.items if squash(text) and squash(text) in squash(q.question)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise PageEditError("More than one question matches. Please send its number.")
    questions = {q.question.lower(): q for q in faq.items}
    close = difflib.get_close_matches(text, questions, n=1, cutoff=0.5)
    if close:
        return questions[close[0]]
    raise PageEditError("I can't find that question. Please send its number (see /faq).")


def build_add(faq: Faq, text: str) -> SnippetChange:
    question, answer = parse_qa(text)
    if any(q.question.lower() == question.lower() for q in faq.items):
        raise PageEditError("That question is already in the FAQ. Use ✏️ Edit question instead.")
    anchor = faq.items[-1].block if faq.items else faq.heading
    new = qa_block(question, answer, faq.sep)
    return SnippetChange([(anchor, anchor + faq.sep + new)],
                         "Add question:\n" + question + "\n" + "\n\n".join(answer))


def build_edit(faq: Faq, qa: QA, text: str) -> SnippetChange:
    question, answer = parse_qa(text)
    if question == qa.question and answer == qa.answer:
        raise PageEditError("Nothing changed. Edit the text and send it back.")
    if question.lower() != qa.question.lower() and any(
            q.question.lower() == question.lower() for q in faq.items):
        raise PageEditError("Another question already has that text.")
    new = qa_block(question, answer, faq.sep, old=qa)
    return SnippetChange([(qa.block, new)],
                         f"Edit question {qa.number}:\n\nBEFORE:\n{qa.text()}\n\n"
                         f"AFTER:\n{question}\n" + "\n\n".join(answer))


def build_remove(qa: QA) -> SnippetChange:
    return SnippetChange([(qa.with_prev, qa.prev)], f"Remove question {qa.number}:\n{qa.text()}")
