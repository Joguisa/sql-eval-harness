import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.text import slugify

SLUG_PATTERN = re.compile(r"^([a-z0-9]+(-[a-z0-9]+)*)?$")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hello World", "hello-world"),
        ("  spaced   out  ", "spaced-out"),
        ("Already-a-slug", "already-a-slug"),
        ("Accented " + chr(0x00E9) + "t" + chr(0x00E9), "accented-ete"),
        ("!!!", ""),
    ],
)
def test_slugify_examples(text: str, expected: str) -> None:
    assert slugify(text) == expected


@given(st.text())
def test_slugify_output_is_a_valid_slug(text: str) -> None:
    assert SLUG_PATTERN.match(slugify(text))


@given(st.text())
def test_slugify_is_idempotent(text: str) -> None:
    once = slugify(text)
    assert slugify(once) == once
