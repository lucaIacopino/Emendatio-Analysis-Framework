"""D-88: the command line of the application: the file is required, except to list things."""

import pytest

import main


@pytest.fixture
def command(monkeypatch):
    """Runs `python main.py ARGS`; the interface must never start."""
    def no_app(*args, **kwargs):
        raise AssertionError("the interface started")
    monkeypatch.setattr(main, "EmendatioApp", no_app)

    def run(*args):
        monkeypatch.setattr("sys.argv", ["main.py", *args])
        return main.main()
    return run


@pytest.mark.parametrize("args", [(), ("--no-analyze",), ("--lang", "it"), ("--model", "m")])
def test_without_a_file_it_says_what_to_do(command, capsys, args):
    with pytest.raises(SystemExit) as stop:
        command(*args)
    out, err = capsys.readouterr()
    assert stop.value.code == 2 and out == ""
    assert "usage: python main.py -f FILE" in err
    assert "no file to proofread: use -f FILE" in err
    assert "samples/solar_system.md" in err and main.Path("samples/solar_system.md").is_file()


@pytest.mark.parametrize("option, shown", [
    ("--list-languages", "en_GB"), ("--list-providers", "qwen3.5:9b"),
    ("--list-models", "one-model")])
def test_the_lists_need_no_file(command, monkeypatch, capsys, option, shown):
    monkeypatch.setattr(main, "list_models", lambda config: ["one-model"])
    assert command(option) == 0
    assert shown in capsys.readouterr().out


def test_a_file_that_does_not_exist(command, capsys):
    assert command("-f", "nothing.md") == 1
    assert "the file 'nothing.md' does not exist" in capsys.readouterr().out


def test_the_help(command, capsys):
    with pytest.raises(SystemExit) as stop:
        command("--help")
    out = " ".join(capsys.readouterr().out.split())
    assert stop.value.code == 0
    assert "file to proofread (required, except with the --list options)" in out
    assert "sample text" not in out and ".tex" in out
