import pytest

from gauntlet import units as module
from gauntlet.units import Unit, units


def complexity(body: str, header: str = "def f(x, y):") -> int:
    (unit,) = units(f"{header}\n" + "".join(f"    {line}\n" for line in body.splitlines()))
    return unit.complexity


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("return x", 1),
        ("if x:\n    return 1\nelif y:\n    return 2\nelse:\n    return 3", 3),
        ("return 1 if x else 2", 2),
        ("for a in x:\n    pass\nelse:\n    pass", 2),
        ("while x:\n    pass", 2),
        ("try:\n    pass\nexcept A:\n    pass\nexcept B:\n    pass\nfinally:\n    pass", 3),
        ("return [a for a in x]", 2),
        ("return {a: b for a in x if a for b in y if a if b}", 6),
        ("return x and y", 2),
        ("return x and y and x or y", 4),
        ("match x:\n    case 1:\n        pass\n    case _:\n        pass", 3),
        ("return lambda a: a if x else y", 2),
        ("with x:\n    assert y", 1),
    ],
)
def test_every_branch_adds_one(body: str, expected: int) -> None:
    assert complexity(body) == expected


def test_async_branches_count_too() -> None:
    assert complexity("async for a in x:\n    pass", "async def f(x, y):") == 2


def test_a_nested_function_is_a_unit_of_its_own_wherever_it_is() -> None:
    source = """if True:
    def outer(x):
        def inner(y):
            return 1 if y else 2
        return inner if x else None


class A:
    class B:
        @wraps(len)
        async def method(self):
            return self
"""
    assert units(source) == [
        Unit("outer", 2, 5, 2),
        Unit("inner", 3, 4, 2),
        Unit("method", 11, 12, 1, mutable=False),
    ]


def test_a_lambda_outside_any_function_is_a_unit() -> None:
    source = "f = lambda x: 1 if x else 2\nclass A:\n    g = lambda self: (\n        lambda: self or 1\n    )\n"
    assert units(source) == [Unit("<lambda>", 1, 1, 2), Unit("<lambda>", 3, 5, 2)]


@pytest.mark.parametrize("comment", ["#lizard forgives", "# GENERATED CODE"])
def test_no_comment_hides_a_function(comment: str) -> None:
    assert [u.name for u in units(f"{comment}\ndef f():\n    {comment}\n    return 1\n")] == ["f"]


@pytest.mark.parametrize(
    ("source", "error"),
    [("def f(:\n", "SyntaxError"), ("x = '\0'\n", "SyntaxError|ValueError"), ("x = '\ud800'\n", "UnicodeEncodeError$")],
)
def test_source_python_cannot_parse_is_an_error(source: str, error: str) -> None:
    with pytest.raises(ValueError, match=f"^({error})"):
        units(source)


def test_source_nested_too_deep_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def too_deep(*args: object, **kwargs: object) -> None:
        raise RecursionError

    monkeypatch.setattr(module, "_units", too_deep)
    with pytest.raises(ValueError, match="^RecursionError$"):
        units("x = 1\n")


@pytest.mark.parametrize(
    ("header", "mutable"),
    [
        ("def f():", True),
        ("@staticmethod\ndef f():", True),
        ("@classmethod\nasync def f():", True),
        ("@property\ndef f():", False),
        ("@builtins.staticmethod\ndef f():", False),
        ("@staticmethod\n@noop\ndef f():", False),
        ("@staticmethod()\ndef f():", False),
        ("def __new__():", False),
        ("def __setattr__():", False),
        ("def __getattribute__():", False),
        ("def __init__():", True),
    ],
)
def test_what_mutmut_never_mutates(header: str, mutable: bool) -> None:
    (unit,) = units(f"{header}\n    return 1\n")
    assert unit.mutable is mutable


@pytest.mark.parametrize("base", ["Enum", "IntFlag", "enum.StrEnum", "Mixin, Flag", "*Flag"])
@pytest.mark.parametrize("hook", ["__init__", "_generate_next_value_"])
def test_some_methods_of_what_mutmut_takes_for_an_enum_are_never_mutated(base: str, hook: str) -> None:
    (method, other) = units(f"class A({base}):\n    def {hook}(self): ...\n    def other(self): ...\n")
    assert (method.mutable, other.mutable) == (False, True)


@pytest.mark.parametrize("header", ["class A:", "class A(Base[Enum]):", "class A(metaclass=Enum):", "def a(Enum=1):"])
def test_an_init_anywhere_else_is_mutated(header: str) -> None:
    assert all(u.mutable for u in units(f"{header}\n    def __init__(self): ...\n"))


@pytest.mark.parametrize(
    ("decorator", "mutable"), [("staticmethod", True), ("(staticmethod)", True), ("\uff53taticmethod", False)]
)
def test_a_decorator_counts_only_as_it_is_spelled(decorator: str, mutable: bool) -> None:
    assert units(f"@{decorator}\ndef f(): ...\n")[0].mutable is mutable


def test_definitions_nested_too_deep_are_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def too_deep(*args: object) -> None:
        raise RecursionError

    monkeypatch.setattr(module, "_definitions", too_deep)
    with pytest.raises(ValueError, match="^RecursionError$"):
        module.definitions("x = 1\n")


def test_equal_definitions_are_numbered_in_order() -> None:
    found = module.definitions("f = lambda: 1\ng = lambda: 2\ndef h(): ...\n")
    assert [(key, lo) for key, (_, lo, _) in found.items()] == [
        (("Lambda", (), 1), 1),
        (("Lambda", (), 2), 2),
        (("FunctionDef", ("h",), 1), 3),
    ]


def test_a_syntax_error_says_on_which_line() -> None:
    with pytest.raises(ValueError, match=r"^SyntaxError on line 2 \(gauntlet itself runs on Python 3\.\d+\)$"):
        units("x = 1\ndef (\n")
