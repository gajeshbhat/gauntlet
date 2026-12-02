from pathlib import Path

import pytest

from gauntlet.config import Config, load


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "gauntlet.toml"
    path.write_text(text)
    return path


def test_defaults(tmp_path: Path) -> None:
    cfg = load(write(tmp_path, 'language = "python"\n'))
    assert cfg == Config(crap_max=8, mutation_min=90, layers=(), src=".")


def test_overrides(tmp_path: Path) -> None:
    text = """
language = "python"
src = "pkg"
[crap]
max = 6
[mutation]
min_score = 95
[layers]
order = ["web", "service", "domain"]
"""
    cfg = load(write(tmp_path, text))
    assert cfg == Config(6, 95, ("web", "service", "domain"), "pkg", explicit=frozenset({"crap", "mutation"}))


@pytest.mark.parametrize("value", ["mutmut", "cosmic-ray"])
def test_choosing_a_mutation_tool_is_an_error_never_a_silent_switch(tmp_path: Path, value: str) -> None:
    with pytest.raises(ValueError, match=r"unknown key\(s\) tool in \[mutation\]"):
        load(write(tmp_path, f'language = "python"\n[mutation]\ntool = "{value}"\n'))


def test_unsupported_language(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="language must be 'python'"):
        load(write(tmp_path, 'language = "cobol"\n'))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('language = "python"\n[crap]\nmax = "8"\n', "max must be an integer between 1 and 1000"),
        ('language = "python"\n[crap]\nmax = 0\n', "max must be an integer between 1 and 1000"),
        ('language = "python"\n[crap]\nmax = true\n', "max must be an integer"),
        ('language = "python"\n[mutation]\nmin_score = 101\n', "min_score must be an integer between 0 and 100"),
        ('language = "python"\nsrc = 5\n', "src must be a string"),
        ('language = "python"\n[layers]\norder = "web"\n', "layers.order must be a list"),
        ('language = "python"\n[layers]\norder = ["web", ""]\n', "layers.order must be a list"),
    ],
)
def test_wrong_types_and_ranges_are_errors(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "gauntlet.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        load(path)


def test_defaults_are_the_documented_ones(tmp_path: Path) -> None:
    path = tmp_path / "gauntlet.toml"
    path.write_text('language = "python"\n')
    cfg = load(path)
    assert (cfg.crap_max, cfg.mutation_min, cfg.src, cfg.layers) == (8, 90, ".", ())


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('language = "cobol"\n', "gauntlet.toml: language must be 'python', the only one gauntlet supports"),
        ('language = "python"\nsrc = 3\n', "src must be a string"),
        ('language = "python"\n[crap]\nmax = 1001\n', "max must be an integer between 1 and 1000"),
        ('language = "python"\n[mutation]\nmin_score = -1\n', "min_score must be an integer between 0 and 100"),
        ('language = "python"\n[layers]\nbogus = 1\n', r"unknown key\(s\) bogus in \[layers\]"),
    ],
)
def test_error_messages_are_specific(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "gauntlet.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match=f"^{tmp_path}/{message}" if message.startswith("gauntlet") else message):
        load(path)


def test_boundary_values_are_accepted(tmp_path: Path) -> None:
    path = tmp_path / "gauntlet.toml"
    path.write_text('language = "python"\n[crap]\nmax = 1\n[mutation]\nmin_score = 0\n')
    assert (load(path).crap_max, load(path).mutation_min) == (1, 0)
    path.write_text('language = "python"\n[crap]\nmax = 1000\n[mutation]\nmin_score = 100\n')
    assert (load(path).crap_max, load(path).mutation_min) == (1000, 100)


@pytest.mark.parametrize(
    "text",
    [
        'language = "python"\nbogus = 1\n',
        'language = "python"\n[crap]\nmax = 0\n',
        'language = "python"\n[mutation]\nmin_score = 200\n',
        'language = "python"\n[layers]\norder = "x"\n',
        'language = "python"\nsrc = 3\n',
    ],
)
def test_every_error_names_the_file(tmp_path: Path, text: str) -> None:
    path = tmp_path / "gauntlet.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match=f"^{path}: "):
        load(path)


@pytest.mark.parametrize("setting", ['roots = ["a/src"]', 'forbid = ["x -> y"]'])
def test_layer_settings_that_are_gone_are_an_error_never_silently_ignored(tmp_path: Path, setting: str) -> None:
    with pytest.raises(ValueError, match=r"unknown key\(s\) (roots|forbid) in \[layers\]"):
        load(write(tmp_path, f"[layers]\n{setting}\n"))


def test_without_a_config_everything_is_a_default_and_src_is_detected(tmp_path: Path) -> None:
    assert load(tmp_path / "gauntlet.toml") == Config()
    for name in ("mypkg", "tests", "docs"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("")
    assert load(tmp_path / "gauntlet.toml").src == "mypkg"  # the one package of a flat layout
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "__init__.py").write_text("")
    assert load(tmp_path / "gauntlet.toml").src == "."  # several: no guess
    (tmp_path / "src").mkdir()
    assert load(tmp_path / "gauntlet.toml").src == "src"
    assert load(write(tmp_path, "[crap]\nmax = 6\n")).src == "src"  # a config that does not say gets the same


def test_a_project_that_is_not_there_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="nope is not a directory$"):
        load(tmp_path / "nope" / "gauntlet.toml")


def test_an_unknown_top_level_key_says_where(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"unknown key\(s\) a, b in the top level$"):
        load(write(tmp_path, "b = 1\na = 2\n"))


@pytest.mark.parametrize("folder", ["tests", "docs", "scripts"])
def test_a_folder_that_is_not_source_is_never_src(tmp_path: Path, folder: str) -> None:
    for name in (folder, "app"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("")
    assert load(tmp_path / "gauntlet.toml").src == "app"
