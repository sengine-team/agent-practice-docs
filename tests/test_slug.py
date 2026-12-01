from agent_practice_docs.core.slug import SlugCounter, github_slug


def test_basic_slug():
    assert github_slug("Hello World") == "hello-world"


def test_strips_punctuation_keeps_hyphen_and_word():
    assert github_slug("Section 1: The *Plan*!") == "section-1-the-plan"


def test_unicode_letters_preserved_lowercased():
    assert github_slug("Café Crème") == "café-crème"


def test_duplicate_disambiguation():
    c = SlugCounter()
    assert c.slug("Notes") == "notes"
    assert c.slug("Notes") == "notes-1"
    assert c.slug("Notes") == "notes-2"
