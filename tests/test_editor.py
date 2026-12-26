"""The external editor in the app (D-68, D-76, D-77, D-79): choice, session, new text, undo."""

import asyncio
import os
import threading
from contextlib import contextmanager, nullcontext

import pytest

import main
import ui.app as app_module
import ui.editor as editor_module
from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from core.textfile import FileStyle
from llm.schema import AnalysisResult, Suggestion
from tests.ui_helpers import pane_text, side_text, summary_text
from ui.app import EmendatioApp
from ui.editor import EDITORS, EditorError, edit_text, resolve_editor
from ui.settings import load_user_settings


# --- which editor -------------------------------------------------------------------
def test_the_setting_wins_then_the_environment_then_nano():
    env = {"VISUAL": "/usr/bin/vim -u NONE", "EDITOR": "micro"}
    assert resolve_editor("emacs", env) == "emacs"
    assert resolve_editor(" Micro ", env) == "micro"
    assert resolve_editor("auto", env) == "vim"
    assert resolve_editor(None, {"VISUAL": "code --wait", "EDITOR": "micro"}) == "micro"
    assert resolve_editor("auto", {"EDITOR": "ed"}) == "nano"
    assert resolve_editor("auto", {"EDITOR": "vim 'broken"}) == "nano"
    assert resolve_editor("auto", {}) == "nano"


# --- one session with a (fake) editor, as a real program ---------------------------------
@pytest.fixture
def fake_editor(tmp_path, monkeypatch):
    """Installs a script called like an editor; returns a function that writes it.
    The script runs `body` with the file in $2 and records its arguments."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(editor_module.tempfile, "tempdir", None)     # read TMPDIR again

    def install(body, name="nano"):
        script = folder / name
        script.write_text(f'#!/bin/sh\necho "$@" > {tmp_path}/args\n{body}\n')
        script.chmod(0o755)
        return tmp_path
    return install


def test_the_text_goes_and_comes_back(fake_editor):
    home = fake_editor(f'cp "$2" {"$TMPDIR"}/seen; stat -c %a "$(dirname "$2")" > $TMPDIR/mode; '
                       'printf "città\\nnew\\n" > "$2"')
    assert edit_text("one\nperché\n", 7, "nano", "thesis.md") == "città\nnew\n"
    line, path = (home / "args").read_text().split()
    assert line == "+7" and path.endswith("/thesis.md")
    assert (home / "tmp" / "seen").read_text() == "one\nperché\n"
    assert (home / "tmp" / "mode").read_text().strip() == "700"      # only for the user
    assert not os.path.exists(path)                                  # nothing left behind


def test_a_byte_order_mark_added_by_the_editor_is_not_text(fake_editor):
    """D-87: e.g. vim with ":set bomb"; it would come before a title on the first line."""
    fake_editor('printf "\\357\\273\\277# One\\n" > "$2"')
    assert edit_text("# One\n", 1, "nano") == "# One\n"


def test_emacs_stays_in_the_terminal(fake_editor):
    home = fake_editor("true", "emacs")
    assert edit_text("x", 3, "emacs") == "x"                         # closed without saving
    assert (home / "args").read_text().startswith("-nw +3 ")


def test_an_editor_that_fails_changes_nothing_and_loses_nothing(fake_editor):
    fake_editor('echo work > "$2"; exit 1')
    with pytest.raises(EditorError) as error:
        edit_text("text", 1, "nano")
    path = str(error.value).split("closed, from ")[1]
    assert open(path).read() == "work\n"                             # the user's work is kept
    editor_module.remove_files()                                     # until the end (D-96)
    assert not os.path.exists(os.path.dirname(path))
    fake_editor("exit 1")
    with pytest.raises(EditorError) as error:
        edit_text("text", 1, "nano")
    assert "can be copied" not in str(error.value) and not editor_module._folders


def test_text_that_cannot_be_read(fake_editor):
    fake_editor('printf "\\377" > "$2"')
    with pytest.raises(EditorError, match="nano did not save the text in UTF-8 .*line 1.*can be copied") as error:
        edit_text("text", 1, "nano")
    assert open(str(error.value).split("closed, from ")[1], "rb").read() == b"\377"
    fake_editor('rm "$2"')
    with pytest.raises(EditorError, match="deleted"):
        edit_text("text", 1, "nano")


def test_an_editor_not_installed(monkeypatch):
    monkeypatch.setattr(editor_module, "is_installed", lambda name: name == "vim")
    with pytest.raises(EditorError, match="micro is not installed. Choose vim in Settings"):
        edit_text("text", 1, "micro")
    monkeypatch.setattr(editor_module, "is_installed", lambda name: False)
    with pytest.raises(EditorError, match="Install it"):
        edit_text("text", 1, "micro")


# --- in the app -----------------------------------------------------------------------------
SOURCE = """# One

The results shows it.

The datas is here.

## Two

The eror is last.
"""
FIXES = {"shows": "show", "datas": "data", "eror": "error"}


class Analyzer:
    def __init__(self):
        self.calls = []

    def __call__(self, context, target):
        self.calls.append(target)
        found = [Suggestion(original=o, replacement=r, category="grammar", severity="error",
                            explanation="x") for o, r in FIXES.items() if o in target]
        return AnalysisResult(has_errors=bool(found), suggestions=found), \
            anchor_suggestions(target, found)


@pytest.fixture
def session(monkeypatch):
    """Replaces the editor: `session.write` is what the user does to the text."""
    class Session:
        write = staticmethod(lambda text: text)
        opened = []                         # (text, line, editor, file name)

    def fake(text, line, name, file_name):
        Session.opened.append((text, line, name, file_name))
        return Session.write(text)
    Session.opened = []
    monkeypatch.setattr(app_module, "edit_text", fake)
    monkeypatch.setattr(EmendatioApp, "suspend", lambda self: nullcontext())
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.delenv("EDITOR", raising=False)
    return Session


async def settle(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()


def run(test, analyzer=None, path=None, wait=True, **options):
    analyzer = analyzer or Analyzer()

    async def go():
        document = Document(SOURCE, chunk_document(SOURCE, 1, 200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=analyzer, source_path=path,
                           chunker=lambda text: chunk_document(text, 1, 200), **options)
        app.notes = []
        notify = app.notify
        app.notify = lambda message, **kw: (app.notes.append(message), notify(message, **kw))
        async with app.run_test(size=(120, 40)) as pilot:
            if wait:
                await settle(app, pilot)
            await test(app, pilot, analyzer)
    asyncio.run(go())


def test_the_editor_gets_the_current_text_at_the_current_line(session, tmp_path):
    async def check(app, pilot, analyzer):
        await pilot.press("n", "a")                          # "shows" -> "show", next: "datas"
        await pilot.press("X")                               # Caps Lock too
        text, line, name, file_name = session.opened[0]
        assert text == SOURCE.replace("shows", "show")
        assert (line, name, file_name) == (5, "nano", "thesis.md")
        assert app.notes[-1] == "No changes from nano."
        app.go_to(SOURCE.index("## Two"))                    # no current suggestion: cursor
        await pilot.press("x")
        assert session.opened[1][1] == 7
    run(check, path=tmp_path / "thesis.md")


@pytest.mark.parametrize("error", [EditorError("nano ended with an error (code 1)"),
                                   OSError("no space left")])
def test_the_app_takes_the_terminal_back_when_the_editor_fails(session, monkeypatch, error):
    """Textual resumes only if the block of suspend() ends without an exception."""
    resumed = []

    @contextmanager
    def suspend(self):
        yield
        resumed.append(True)
    monkeypatch.setattr(EmendatioApp, "suspend", suspend)

    def fail(text):
        raise error
    monkeypatch.setattr(session, "write", staticmethod(fail))

    async def check(app, pilot, analyzer):
        await pilot.press("x")
        assert resumed == [True] and app.document.corrected_text() == SOURCE
        assert app.notes[-1] == f"External editor: {error}."
    run(check)


def test_the_line_is_the_one_of_the_text_in_the_editor(session):
    """A correction added a line: the number for the editor is not the reference one."""
    async def check(app, pilot, analyzer):
        app.document.edit(0, "show\nagain")
        app.refresh_all()
        app.set_current(next(s for s in app.document.suggestions
                             if app.document.suggestions[s].suggestion.original == "eror"))
        assert app.document.suggestion_lines(app.current) == (9, 9)
        await pilot.press("x")
        text, line, *_ = session.opened[0]
        assert line == 10 and "eror" in text.split("\n")[line - 1]
    run(check)


def test_a_changed_part_is_analyzed_again_and_the_rest_stays(session):
    async def check(app, pilot, analyzer):
        await pilot.press("n", "a")
        analyzer.calls.clear()
        session.write = lambda text: text.replace("The datas is here.",
                                                  "The numbers was here.\nAnother eror.")
        await pilot.press("x")
        await settle(app, pilot)
        assert analyzer.calls == ["The numbers was here.\nAnother eror."]   # only that part
        assert "The results show it." in pane_text(app)                     # still applied
        assert [r.strip() for r in summary_text(app) if r.strip()[0] == "L"] == [
            "L6   eror", "L10  eror"]
        assert "Analyzing 1 changed part(s) again" in app.notes[-1]
        assert "1 suggestion(s) on the changed words removed" in app.notes[-1]
        app.set_current(0)
        await pilot.press("r")                                              # and revertible
        assert "The results shows it." in pane_text(app)
    run(check)


def test_u_undoes_the_edit_and_then_the_decisions(session):
    async def check(app, pilot, analyzer):
        await pilot.press("n", "a")                          # "shows" accepted
        before, rows = pane_text(app), summary_text(app)
        session.write = lambda text: "New first line.\n\n" + text.replace("datas", "numbers")
        await pilot.press("x")
        await settle(app, pilot)
        assert "L9   eror" not in summary_text(app) and "datas" not in " ".join(summary_text(app))
        session.write = lambda text: text.replace("last", "final")
        await pilot.press("x")
        await settle(app, pilot)
        analyzer.calls.clear()
        await pilot.press("U")                               # the second edit, Caps Lock too
        assert "The eror is last." in pane_text(app) and "numbers" in pane_text(app)
        assert "undone" in app.notes[-1]
        await pilot.press("u")                               # the first one
        assert pane_text(app) == before and summary_text(app) == rows
        assert app.query_one("#text").document is app.document
        await settle(app, pilot)
        assert analyzer.calls == []                          # its analysis came back with it
        await pilot.press("u")                               # the decision
        assert pane_text(app) == SOURCE.rstrip("\n")
        await pilot.press("u")
        assert app.notes[-1] == "Nothing to undo."
    run(check)


def test_the_column_titles_follow_the_width_of_the_line_numbers(session):
    async def check(app, pilot, analyzer):
        def columns():
            row = app.query_one("#text").render_line(0).text
            return str(app.query_one("#titles").render()).index("│"), row.index("│")
        session.write = lambda text: "More.\n\n" * 50 + text       # three digits, not one
        await pilot.press("x")
        assert columns()[0] == columns()[1]
        await pilot.press("u")
        assert columns()[0] == columns()[1]
    run(check)


def test_undoing_an_edit_while_its_new_part_is_analyzed(session):
    """The answer about the undone text is thrown away, and the rest is still analyzed."""
    waiting, go_on = threading.Event(), threading.Event()

    class Slow(Analyzer):
        def __call__(self, context, target):
            if "numbers" in target:
                waiting.set()
                go_on.wait(10)
            return super().__call__(context, target)

    async def check(app, pilot, analyzer):
        rows = summary_text(app)
        session.write = lambda text: text.replace("datas", "numbers")
        await pilot.press("x")
        while not waiting.is_set():
            await pilot.pause(0.01)
        await pilot.press("u")
        go_on.set()
        await settle(app, pilot)
        assert summary_text(app) == rows and pane_text(app) == SOURCE.rstrip("\n")
        assert not app.queue and not app.analysis_running and app.document.stale_chunks() == []
    run(check, analyzer=Slow())


def test_the_structure_follows_the_new_text(session):
    async def check(app, pilot, analyzer):
        session.write = lambda text: text.replace("## Two", "# Second chapter\n\n## New two")
        await pilot.press("x")
        await settle(app, pilot)
        titles = [row for row in summary_text(app) if not row.strip().startswith("L")]
        assert titles == ["One", "Second chapter", "  New two"]
        assert app.query_one("#text").document is app.document
        assert pane_text(app) == app.document.corrected_text().rstrip("\n")
    run(check)


def test_the_cursor_goes_to_the_change_if_the_current_error_is_gone(session):
    async def check(app, pilot, analyzer):
        await pilot.press("n", "n", "n")                     # "eror", last line
        session.write = lambda text: text.replace("The eror is last.", "The end.")
        await pilot.press("x")
        await pilot.pause()
        assert app.current is None
        assert app.document.source[app.cursor:].startswith("nd.")
    run(check)


def test_save_after_the_editor_never_writes_the_original(session, tmp_path):
    path = tmp_path / "thesis.md"
    path.write_text(SOURCE, encoding="utf-8")

    async def check(app, pilot, analyzer):
        session.write = lambda text: "Completely new.\n"
        await pilot.press("x")
        await settle(app, pilot)
        assert app.has_unsaved_changes
        await pilot.press("s")
        await pilot.pause()
        assert (tmp_path / "thesis.corrected.md").read_text() == "Completely new.\n"
        assert path.read_text(encoding="utf-8") == SOURCE
        assert not app.has_unsaved_changes
    run(check, path=path)


def test_without_a_model_the_changed_parts_wait(session):
    async def go():
        document = Document(SOURCE, chunk_document(SOURCE, 1, 200))
        app = EmendatioApp(document, "md", "t.md", "m")
        async with app.run_test(size=(120, 40)) as pilot:
            session.write = lambda text: text + "More.\n"
            await pilot.press("x")
            await pilot.pause()
            assert pane_text(app).endswith("More.")
            assert not app.queue and not app.analysis_running
    asyncio.run(go())


def test_an_empty_text_and_back(session):
    async def check(app, pilot, analyzer):
        session.write = lambda text: ""
        await pilot.press("x")
        await settle(app, pilot)
        assert pane_text(app) == "" and app.document.chunks == []
        await pilot.press("n", "p", "right", "down", "a", "u", "g")      # nothing breaks
        session.write = lambda text: SOURCE
        await pilot.press("x")
        await settle(app, pilot)
        assert len(app.document.suggestions) == 3
    run(check)


def test_an_answer_about_the_old_text_is_thrown_away(session):
    """The editor closes while the model is still working on a chunk of the old text."""
    waiting, go_on = threading.Event(), threading.Event()

    class Slow(Analyzer):
        def __call__(self, context, target):
            if target.startswith("The results") and not waiting.is_set():
                waiting.set()
                go_on.wait(10)
            return super().__call__(context, target)

    async def check(app, pilot, analyzer):
        while not waiting.is_set():
            await pilot.pause(0.01)
        session.write = lambda text: "A new first eror.\n\n" + text
        await pilot.press("x")
        go_on.set()
        await settle(app, pilot)
        document = app.document
        assert all(c.state in ("clean", "has_suggestions") for c in document.chunks)
        for s in document.suggestions.values():              # each one on its own words
            chunk = document.chunks[s.chunk_id].chunk
            assert chunk.text[s.anchor.start:s.anchor.end] == s.suggestion.original
        assert len(document.suggestions) == 4
        assert not app.analysis_running and not app.queue
    run(check, analyzer=Slow(), wait=False)


def test_chunks_that_no_longer_exist_are_not_analyzed(session):
    """The queue has the numbers of the old chunks; the new text is much shorter."""
    waiting, go_on = threading.Event(), threading.Event()

    class Slow(Analyzer):
        def __call__(self, context, target):
            if not waiting.is_set():
                waiting.set()
                go_on.wait(10)
            return super().__call__(context, target)

    async def check(app, pilot, analyzer):
        while not waiting.is_set():
            await pilot.pause(0.01)
        session.write = lambda text: "Only a eror.\n"
        await pilot.press("x")
        go_on.set()
        await settle(app, pilot)
        assert analyzer.calls == ["# One", "Only a eror."]
        assert len(app.document.suggestions) == 1
    run(check, analyzer=Slow(), wait=False)


def test_a_changed_part_says_so_until_it_is_analyzed(session):
    async def check(app, pilot, analyzer):
        app.analyzer = None                                  # nobody analyzes it
        session.write = lambda text: text.replace("The results shows it.",
                                                  "The results shows it.\nNew line.")
        await pilot.press("x")
        await pilot.pause()
        assert "↻ changed in the editor: to analyze again" in side_text(app)
        app.analyzer = analyzer
        await pilot.press("ctrl+r")
        await settle(app, pilot)
        assert "↻" not in side_text(app)
    run(check)


def test_if_the_model_is_down_the_change_is_not_lost(session):
    from llm.errors import ProviderError

    class Down(Analyzer):
        down = False

        def __call__(self, context, target):
            if self.down:
                raise ProviderError("server down", "unreachable")
            return super().__call__(context, target)

    async def check(app, pilot, analyzer):
        analyzer.down = True
        session.write = lambda text: text.replace("The results shows it.",
                                                  "The results shows it.\nNew line.")
        await pilot.press("x")
        await settle(app, pilot)
        assert "server down" in side_text(app)
        assert "shows" in " ".join(summary_text(app))        # its line was not touched
        assert app.command_states()["reanalyze"][0]
        analyzer.down = False
        await pilot.press("ctrl+r")
        await settle(app, pilot)
        assert "server down" not in side_text(app)
    run(check, analyzer=Down())


def test_problems_are_reported_and_change_nothing(monkeypatch):
    async def check(app, pilot, analyzer):
        before = app.document
        await pilot.press("x")                               # headless: no terminal to leave
        assert "cannot be left" in app.notes[-1]
        monkeypatch.setattr(EmendatioApp, "suspend", lambda self: nullcontext())
        monkeypatch.setattr(editor_module, "is_installed", lambda name: False)
        await pilot.press("x")
        assert "is not installed" in app.notes[-1]
        assert app.document is before
    run(check)


# --- choice in Settings ------------------------------------------------------------------------
def test_choose_the_editor_in_settings(session):
    async def check(app, pilot, analyzer):
        await pilot.press("o")
        await pilot.pause()
        buttons = app.screen.query("#editor-set RadioButton")
        assert {b.name for b in buttons} == {*EDITORS, "auto"}
        await pilot.click("#editor-micro")
        await pilot.press("escape")                          # cancel: nothing changes
        await pilot.pause()
        assert app.editor == "auto"
        await pilot.press("o")
        await pilot.pause()
        await pilot.click("#editor-micro")
        await pilot.press("s")
        await pilot.pause()
        assert app.editor == "micro"
        assert load_user_settings()[0]["ui"]["editor"] == "micro"
        await pilot.press("x")
        assert session.opened[-1][2] == "micro"
    run(check)
    assert main.choose_view({"ui": {"editor": "vim"}})[2] == "micro"       # at the next start


def test_an_unknown_editor_in_the_settings_is_auto():
    from ui.settings import editor_option
    assert editor_option({"editor": "notepad"}) == "auto" == editor_option({})
    assert editor_option({"editor": "Vim"}) == "vim"


def test_the_editor_keeps_the_line_ending_of_the_file(session, tmp_path):
    """D-84: the temporary file has \\n; what is saved has the ending of the document."""
    path = tmp_path / "thesis.md"
    path.write_bytes(SOURCE.replace("\n", "\r\n").encode())

    async def check(app, pilot, analyzer):
        app.file_style = FileStyle("\r\n")
        session.write = lambda text: "Completely new.\n\nTwo lines.\n"
        await pilot.press("x")
        await settle(app, pilot)
        await pilot.press("s")
        await pilot.pause()
        assert (tmp_path / "thesis.corrected.md").read_bytes() == \
            b"Completely new.\r\n\r\nTwo lines.\r\n"
    run(check, path=path)
