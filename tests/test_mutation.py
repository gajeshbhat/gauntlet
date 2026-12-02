from pathlib import Path

import pytest

from gauntlet.mutation import check, places, unmutated
from gauntlet.results import Mutation
from gauntlet.scope import Scope, parse

MODULE = """import os


def first(x):
    return x


class Box:
    size = 1

    def area(self):
        return (
            self.size
        )

    @staticmethod
    async def later():
        return 1


@os.wraps
def last():
    return os.sep
"""


def write(root: Path, rel: str, text: str) -> str:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text)
    return rel


def score(text: str) -> Mutation:
    return check(text, {}, Scope())


# ---- the score
def test_killed_timeout_and_segfault_are_caught_and_skipped_is_no_mutant() -> None:
    text = """Mutant results

    m.x_a__mutmut_1: killed
    m.x_a__mutmut_2: survived
    m.x_b__mutmut_1: timeout
    m.x_b__mutmut_2: skipped
    m.x_c__mutmut_1: no tests
    m.x_d__mutmut_1: segfault
    m.x_d__mutmut_2:
"""
    assert score(text) == Mutation(60.0, ["m.x_a__mutmut_2: survived", "m.x_c__mutmut_1: no tests"], 3, 5)


@pytest.mark.parametrize("text", ["", "m.x_a__mutmut_1: skipped\n"])
def test_a_report_without_mutants_is_an_error(text: str) -> None:
    with pytest.raises(ValueError, match="^no mutants found: mutmut found nothing to change in the source$"):
        score(text)


def test_mutants_that_were_all_never_checked_mean_mutmut_did_not_run() -> None:
    with pytest.raises(ValueError, match="^mutmut checked no mutant: its tests never ran"):
        score("m.x_a__mutmut_1: not checked\nm.x_a__mutmut_2: not checked\n")
    assert score("m.x_a__mutmut_1: killed\nm.x_a__mutmut_2: not checked\n").pct == 50.0  # one ran: a real score


# ---- where mutants are
@pytest.mark.parametrize(
    ("rel", "module"),
    [
        ("pkg/mod.py", "pkg.mod"),
        ("src/pkg/mod.py", "pkg.mod"),
        ("source/pkg/mod.py", "source.pkg.mod"),  # only a leading src/ is dropped
        ("lib/src/mod.py", "lib.src.mod"),
        ("src/pkg/__init__.py", "pkg"),
        ("top.py", "top"),
    ],
)
def test_a_function_goes_by_the_name_mutmut_gives_it(tmp_path: Path, rel: str, module: str) -> None:
    write(tmp_path, rel, MODULE)
    assert places(tmp_path, [rel]) == {
        f"{module}.x_first": (rel, 4, 5),
        f"{module}.xǁBoxǁarea": (rel, 11, 14),
        f"{module}.xǁBoxǁlater": (rel, 17, 18),  # a lone @staticmethod is mutated; `last`, decorated, is not
    }


def test_only_the_files_that_were_mutated_count_never_a_decoy_with_the_same_module_name(tmp_path: Path) -> None:
    write(tmp_path, "app/risky.py", "\n\ndef grade():\n    return 1\n")
    real = write(tmp_path, "src/app/risky.py", "def grade():\n    return 1\n")
    assert places(tmp_path, [real]) == {"app.risky.x_grade": (real, 1, 2)}
    with pytest.raises(ValueError, match=r"^mutmut cannot tell app/risky\.py and src/app/risky\.py apart: rename one$"):
        places(tmp_path, ["app/risky.py", real])


def test_a_package_and_a_module_with_one_name_are_told_apart_or_refused(tmp_path: Path) -> None:
    for rel in ("src/pkg/__init__.py", "src/pkg.py"):
        write(tmp_path, rel, "def f():\n    return 1\n")
    with pytest.raises(ValueError, match="cannot tell"):
        places(tmp_path, ["src/pkg/__init__.py", "src/pkg.py"])


def test_functions_that_share_a_name_have_no_place_because_either_could_have_the_mutants(tmp_path: Path) -> None:
    source = """def f(): ...
def f(): ...
class A:
    def g(self): ...
    def g(self): ...
    def h(self): ...
@overload
def k(): ...
def k(): ...
"""
    rel = write(tmp_path, "m.py", source)
    assert places(tmp_path, [rel]) == {"m.xǁAǁh": (rel, 6, 6), "m.x_k": (rel, 9, 9)}  # mutmut skips the decorated k


def test_source_python_cannot_parse_and_paths_outside_are_errors(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="^SyntaxError on line 1 "):
        places(tmp_path, [write(tmp_path, "bad.py", "def f(:\n")])
    with pytest.raises(ValueError, match="escapes the project root"):
        places(tmp_path, ["../x.py"])


# ---- survivors and scopes, with f on lines 1-2 and g on 4-5 of m.py
WHERE = {"m.x_f": ("m.py", 1, 2), "m.x_g": ("m.py", 4, 5), "m.x_odd__mutmut_name": ("m.py", 7, 8)}


def test_a_survivor_says_where_its_code_is_and_what_it_changed() -> None:
    text = "m.x_g__mutmut_1: survived\t `a < b` -> `a <= b` \nm.x_f__mutmut_1: killed\tx\nplain: survived\tswap\n"
    text += "m.x_odd__mutmut_name__mutmut_4: survived\n"
    assert check(text, WHERE, Scope()).survivors == [
        "m.py:4: m.x_g__mutmut_1: survived [`a < b` -> `a <= b`]",
        "plain: survived [swap]",
        "m.py:7: m.x_odd__mutmut_name__mutmut_4: survived",
    ]


def test_a_scope_judges_only_the_mutants_whose_function_it_touches() -> None:
    text = "m.x_f__mutmut_1: killed\nm.x_f__mutmut_2: survived\nm.x_g__mutmut_1: survived\n"
    assert check(text, WHERE, Scope()).total == 3
    assert check(text, WHERE, parse(["m.py:2-3"])) == Mutation(50.0, ["m.py:1: m.x_f__mutmut_2: survived"], 1, 2)


def test_under_a_scope_a_mutant_nobody_can_place_counts_only_when_it_survived() -> None:
    text = "m.x_f__mutmut_1: killed\nlost: killed\nstray: survived\n"
    assert check(text, WHERE, parse(["m.py"])) == Mutation(50.0, ["stray: survived"], 1, 2)
    assert check(text, WHERE, Scope()).total == 3  # without a scope every mutant counts


def test_a_scope_that_touches_no_mutant_is_an_error() -> None:
    with pytest.raises(ValueError, match="^no mutants in scope: it touches no code mutmut changed$"):
        check("m.x_f__mutmut_1: killed\nlost: killed\n", WHERE, parse(["other.py"]))


# ---- functions without mutants
IF = "return 1 if x else 2"


def without(root: Path, source: str, mutants: str, *only: str) -> list[str]:
    rel = write(root, "m.py", source)
    return unmutated(mutants, places(root, [rel]), root, [rel], parse(list(only)))


def test_a_branching_function_needs_a_mutant_whatever_became_of_it(tmp_path: Path) -> None:
    source = f"def f(x):\n    {IF}\n\n\ndef g(x):\n    {IF} if x else 3\n\n\ndef plain():\n    return 1\n"
    f, g = "m.py:1: f has 1 branch and no mutants", "m.py:5: g has 2 branches and no mutants"
    assert without(tmp_path, source, "m.x_plain__mutmut_1: killed\n") == [f, g]
    assert without(tmp_path, source, "m.x_f__mutmut_1: survived\n") == [g]
    assert without(tmp_path, source, "m.x_f__mutmut_1: killed\nm.x_g__mutmut_1: killed\n") == []
    assert without(tmp_path, source, "m.x_plain__mutmut_1: killed\n", "m.py:6-6") == [g]
    assert without(tmp_path, source, "m.x_f__mutmut_1: skipped\nm.x_g__mutmut_1: killed\n") == [f]


def test_what_is_inside_a_mutated_function_is_mutated_with_it_unless_mutmut_skips_it(tmp_path: Path) -> None:
    source = f"""def outer():
    def plain(x):
        {IF}

    @noop
    def decorated(x):
        def deeper(y):
            return y or 1

        {IF}

    class Local:
        def method(self, x):
            {IF}

        def __new__(cls, x):
            {IF}
"""
    assert without(tmp_path, source, "m.x_outer__mutmut_1: killed\n") == [
        "m.py:6: decorated has 1 branch and no mutants",
        "m.py:7: deeper has 1 branch and no mutants",
        "m.py:16: __new__ has 1 branch and no mutants",
    ]


def test_every_file_is_looked_at_even_one_mutmut_was_not_given(tmp_path: Path) -> None:
    mutated = write(tmp_path, "src/a.py", f"def f(x):\n    {IF}\n")
    other = write(tmp_path, "other.py", f"def f(x):\n    {IF}\n")  # the same lines, in another file
    where = places(tmp_path, [mutated])
    found = unmutated("a.x_f__mutmut_1: killed\n", where, tmp_path, [mutated, other], Scope())
    assert found == ["other.py:1: f has 1 branch and no mutants"]


# ---- tests next to the code
@pytest.mark.parametrize(
    "rel", ["test_m.py", "src/app/m_test.py", "src/app/tests/m.py", "src/test/m.py", "src/app/conftest.py"]
)
def test_a_caught_mutant_in_a_test_never_raises_the_score_but_a_survivor_lowers_it(rel: str) -> None:
    where = {**WHERE, "t.x_test_a": (rel, 1, 2)}
    code = "m.x_f__mutmut_1: killed\nm.x_f__mutmut_2: survived\n"
    assert check(f"{code}t.x_test_a__mutmut_1: killed\n", where, Scope()).pct == 50.0
    assert check(f"{code}t.x_test_a__mutmut_1: survived\n", where, Scope()).total == 3
    with pytest.raises(ValueError, match="^no mutants in scope"):
        check("t.x_test_a__mutmut_1: killed\n", where, Scope())


def test_a_name_that_only_contains_test_is_ordinary_code() -> None:
    where = {"m.x_f": ("src/contest/testing_latest.py", 1, 2)}
    assert check("m.x_f__mutmut_1: killed\n", where, Scope()).pct == 100.0


def test_the_functions_of_every_mutated_file_are_placed(tmp_path: Path) -> None:
    a = write(tmp_path, "src/app/a.py", "def f():\n    return 1\n")
    b = write(tmp_path, "src/app/b.py", "class B:\n    @staticmethod\n    def g():\n        return 2\n")
    assert places(tmp_path, [a, b]) == {"app.a.x_f": (a, 1, 2), "app.b.xǁBǁg": (b, 3, 4)}
