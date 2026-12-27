"""What a text or a file name becomes, and when that is left to a person."""

import pytest

from drivenorm.normalize.words import changed, new_name, replacements

ASK = None  # the tool must not decide this


def fixed(check, value, wanted, text):
    sure, unsure = replacements(check, value, wanted, text)
    if unsure:
        assert not sure, "use one place per case"
        return ASK
    return changed(text, sure)


@pytest.mark.parametrize(
    ("value", "wanted", "text", "after"),
    [
        ("em dash", "hyphen", "closed\u2014take", "closed - take"),
        ("em dash", "hyphen", "closed \u2014 take", "closed - take"),
        ("em dash", "en dash", "closed \u2014 take", "closed \u2013 take"),
        ("em dash", "hyphen", "closed \u2014take", ASK),
        ("em dash", "hyphen", "closed\u2014", ASK),
        ("em dash", "hyphen", "a \u2014\u2014 b", ASK),
        ("em dash", "hyphen", "3\u20145", ASK),
        ("em dash", "en dash", "closed\u2014take", ASK),
        ("em dash", "minus sign", "a \u2014 b", ASK),
        ("em dash", "something else", "a \u2014 b", ASK),
        ("en dash", "hyphen", "3\u20135", "3-5"),
        ("en dash", "hyphen", "Mon\u2013Fri", "Mon-Fri"),
        ("en dash", "em dash", "Mon\u2013Fri", ASK),
        ("hyphen", "em dash", "closed - take", "closed \u2014 take"),
        ("minus sign", "hyphen", "\u22125", "-5"),
        ("minus sign", "hyphen", "a\u2212b", ASK),
        ("non-breaking hyphen", "hyphen", "a\u2011b", "a-b"),
        ("non-breaking hyphen", "em dash", "a\u2011b", ASK),
    ],
)
def test_a_dash(value, wanted, text, after):
    assert fixed("dash", value, wanted, text) == after


@pytest.mark.parametrize(
    ("wanted", "text", "after"),
    [
        ("curly", 'He said "yes" to it', "He said \u201cyes\u201d to it"),
        ("curly", '("yes")', "(\u201cyes\u201d)"),
        ("curly", "don't", "don\u2019t"),
        ("curly", "say 'tis so", ASK),
        ("curly", 'one " alone', ASK),
        ("curly", 'a" b"', ASK),
        ("straight", "\u201cyes\u201d", '"yes"'),
        ("straight", "don\u2019t", "don't"),
        ("neither", "\u201cyes\u201d", ASK),
    ],
)
def test_quotes(wanted, text, after):
    now = "curly" if wanted == "straight" or "\u201c" in text else "straight"
    assert fixed("quotes", now, wanted, text) == after


@pytest.mark.parametrize(
    ("check", "value", "wanted", "text", "after"),
    [
        ("arrow", "typed ->", "→", "a -> b", "a → b"),
        ("arrow", "→", "typed ->", "a → b", "a -> b"),
        ("arrow", "→", "", "a → b", ASK),
        ("box symbol", "□", "❏", "□ milk", "❏ milk"),
        ("box symbol", "□", "", "□ milk", ASK),
        ("hidden character", "zero-width space", "", "a\u200bb", "ab"),
        ("hidden character", "no-break space", "", "a\u00a0b", "a b"),
        ("hidden character", "replacement character", "", "a\ufffdb", ASK),
    ],
)
def test_other_characters(check, value, wanted, text, after):
    assert fixed(check, value, wanted, text) == after


@pytest.mark.parametrize(
    ("name", "check", "value", "wanted", "after"),
    [
        ("Log #7", "name numbering", "#1", "- 1", "Log - 7"),
        ("Log - 7", "name numbering", "- 1", "(1)", "Log (7)"),
        ("Log (7)", "name numbering", "(1)", "1", "Log 7"),
        ("Log #7", "name numbering", "#1", "", ASK),
        ("Invoice: May", "name separator", "colon", "dash with spaces", "Invoice - May"),
        ("Invoice - May", "name separator", "dash with spaces", "colon", "Invoice: May"),
        ("A: B: C", "name separator", "colon", "dash with spaces", ASK),
        ("Invoice: May", "name style", "Category: Title", "Category - Title", "Invoice - May"),
        ("Invoice: May", "name style", "Category: Title", "Title", ASK),
        ("May", "name style", "Title", "Category: Title", ASK),
        ("May", "name style", "Title", "something else", ASK),
        ("Trip \u2014 May", "dash in name", "em dash", "hyphen", "Trip - May"),
        ("Trip \u2014May", "dash in name", "em dash", "hyphen", ASK),
        ("Plan.docx", "name extension", ".docx", "", "Plan"),
        ("Plan*", "name marker", "*", "", "Plan"),
        ("Plan  B", "name spacing", "extra spaces", "", "Plan B"),
        ("Plan", "name marker", "*", "", "Plan"),
    ],
)
def test_a_name(name, check, value, wanted, after):
    new, done = new_name(name, [(check, value, wanted)], google=True)
    assert (new if done else ASK) == after
    assert done or new == name


@pytest.mark.parametrize(
    ("check", "value", "wanted", "text"),
    [
        ("dash", "en dash", "hyphen", "https://example.org/Michelson\u2013Morley"),
        ("dash", "em dash", "hyphen", "write to a\u2014b@example.org"),
        ("dash", "hyphen", "en dash", "x = 10 - 5"),
        ("dash", "em dash", "hyphen", "\u201cBut I\u2014\u201d she said"),
        ("dash", "em dash", "hyphen", "Wait\u2014!"),
        ("dash", "em dash", "hyphen", "(\u2014)"),
        ("quotes", "straight", "curly", 'a "Top 10" list'),
        ("quotes", "straight", "curly", 'say:"hello"'),
        ("quotes", "straight", "curly", '{"a": "b"}'),
        ("arrow", "typed ->", "→", "p->next"),
    ],
)
def test_a_character_that_may_mean_something_else_is_left(check, value, wanted, text):
    assert fixed(check, value, wanted, text) is ASK


def test_a_number_that_belongs_to_the_name_is_left():
    assert new_name("Boeing 737", [("name numbering", "1", "#1")], google=True) == (
        "Boeing 737", set())  # fmt: skip
