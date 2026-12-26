"""D-88: the command line of the application: the file is required, except to list things."""

import pytest

import main
from evaluation import metrics, run_experiment
from scripts import show_chunks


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


LATIN = "Una citt\u00e0.\n".encode("cp1252")


def said_not_utf8(capsys, name):
    out, err = capsys.readouterr()
    return err == "" and out.startswith("Error: the file '") and name in out \
        and "is not saved in UTF-8" in out and out.count("\n") == 1


def test_a_file_that_is_not_utf8_ends_with_a_message(command, tmp_path, monkeypatch, capsys):
    """D-89: application, experiments, gold standard and show_chunks."""
    path = tmp_path / "tesi.md"
    path.write_bytes(LATIN)
    assert command("-f", str(path)) == 1 and said_not_utf8(capsys, "tesi.md")

    monkeypatch.setattr(run_experiment, "unload_model", None)          # it stops before
    assert run_experiment.main([str(path), "--allow-dirty",
                                "--runs-dir", str(tmp_path / "runs")]) == 1
    assert said_not_utf8(capsys, "tesi.md") and not (tmp_path / "runs").exists()

    monkeypatch.setattr("sys.argv", ["show_chunks", str(path)])
    assert show_chunks.main() == 1 and said_not_utf8(capsys, "tesi.md")

    gold = tmp_path / "tesi.gold.toml"
    gold.write_text('source = "tesi.md"\nsource_sha256 = ""\nerror = []\n')
    run = tmp_path / "run.jsonl"
    run.write_text("{}\n")
    monkeypatch.setattr("sys.argv", ["metrics", str(run), "--gold", str(gold)])
    assert metrics.main() == 1 and said_not_utf8(capsys, "tesi.md")
    gold.write_bytes(LATIN)
    assert metrics.main() == 1 and said_not_utf8(capsys, "tesi.gold.toml")


def test_the_format_is_checked_before_the_encoding(command, tmp_path, capsys):
    """Saving a Word document in UTF-8 would not help."""
    path = tmp_path / "tesi.docx"
    path.write_bytes(LATIN)
    assert command("-f", str(path)) == 1
    assert "unsupported format from extension '.docx'" in capsys.readouterr().out
