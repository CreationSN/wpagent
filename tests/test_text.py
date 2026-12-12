"""Offline tests for HTML cleaning and chunking (no Docker/Ollama needed)."""
from app.rag import chunk_text, clean_html


def test_clean_html_strips_tags_comments_shortcodes():
    raw = (
        "<!-- wp:paragraph --><p>Opening hours: 9&ndash;17.</p><!-- /wp:paragraph -->"
        "<script>alert(1)</script><style>p{}</style>"
        '[gallery ids="1,2"]<h2>Prices</h2><p>Basic&nbsp;plan&nbsp;is 10&euro;.</p>'
    )
    text = clean_html(raw)
    assert "wp:paragraph" not in text
    assert "alert" not in text and "p{}" not in text
    assert "gallery" not in text
    assert "Opening hours: 9–17." in text
    assert "Basic plan is 10€." in text
    assert "Prices" in text


def test_short_text_is_one_chunk():
    assert chunk_text("Hello world.", size=700, overlap=120) == ["Hello world."]
    assert chunk_text("   ", size=700, overlap=120) == []


def test_chunks_respect_size_overlap_and_words():
    sentences = [f"Sentence number {i} talks about topic {i % 7}." for i in range(200)]
    text = " ".join(sentences)
    chunks = chunk_text(text, size=700, overlap=120)

    assert len(chunks) > 5
    assert all(len(c) <= 700 for c in chunks)
    # Every word of the source is covered.
    joined = " ".join(chunks)
    for s in (sentences[0], sentences[100], sentences[-1]):
        assert s in joined
    # Neighbouring chunks overlap, and chunks never start mid-word.
    for a, b in zip(chunks, chunks[1:]):
        assert b.split()[0] in a
        assert text.find(b) == 0 or text[text.find(b) - 1] == " "


def test_inline_tags_stay_on_one_line():
    from app.rag import clean_html
    text = clean_html('<ul><li><strong>Grilled sea bass</strong> – 27.00 € (GF)</li><li>Tea – 4 €</li></ul>')
    assert "Grilled sea bass – 27.00 € (GF)" in text.split("\n")


def test_split_sections_uses_heading_path():
    from app.rag import split_sections
    raw = ("<h1>Cafe</h1><p>Intro.</p><h2>Menu</h2><h3>Mains</h3><p>Fish – 20 €</p>"
           "<h3>Desserts</h3><p>Cake – 7 €</p><h2>Hours</h2><p>Mon closed</p>")
    assert split_sections(raw) == [
        ("Cafe", "Intro."),
        ("Cafe > Menu > Mains", "Fish – 20 €"),
        ("Cafe > Menu > Desserts", "Cake – 7 €"),
        ("Cafe > Hours", "Mon closed"),
    ]


def test_split_sections_without_headings():
    from app.rag import split_sections
    assert split_sections("<p>Just text.</p>") == [("", "Just text.")]
