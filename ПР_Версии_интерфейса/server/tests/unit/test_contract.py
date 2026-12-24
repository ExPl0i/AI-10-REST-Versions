"""Контракт версии 2: документ верный, правила стиля соблюдены, код делает то, что обещано (Т4.Б3.2)."""

import sys
from pathlib import Path

from openapi_spec_validator import validate

sys.path.insert(0, str(Path(__file__).parents[2] / "tools"))
import contract  # noqa: E402
import style  # noqa: E402


def test_document_is_valid():
    validate(contract.load())


def test_style():
    assert style.check(contract.load()) == []


def test_code_keeps_the_contract():
    assert contract.check() == []
