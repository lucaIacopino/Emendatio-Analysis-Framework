"""U5: re-analysis queue (Ctrl+R), save and the warnings before saving and quitting
(C-08, D-49). Headless, with fake analyzers (no model)."""

import asyncio

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from llm.analyze import AnalysisError
from llm.schema import AnalysisResult, Suggestion
from tests.ui_helpers import side_text
from ui.app import ChoiceScreen, EmendatioApp

P1 = "The results shows that the method works."
P2 = "Our experiments was repeated twice."
SOURCE = f"{P1}\n\n{P2}\n"
FIXES = {"results shows": "results show", "experiments was": "experiments were"}


def sug(original, replacement):
    return Suggestion(original=original, replacement=replacement, category="grammar",
                      severity="error", explanation="test")


class Analyzer:
    """Fake model: one fix per known error; records the calls; can be told to fail."""

    def __init__(self):
        self.calls = []
        self.fail_on = set()          # targets that raise AnalysisError
        self.forget = set()           # originals not proposed any more

    def __call__(self, context, target):
        self.calls.append((context, target))
        if target in self.fail_on:
            raise AnalysisError("invalid answer")
        found = [sug(o, r) for o, r in FIXES.items() if o in target and o not in self.forget]
        return AnalysisResult(has_errors=bool(found), suggestions=found), \
            anchor_suggestions(target, found)


def run(test, path=None, analyzer=None):
    analyzer = analyzer or Analyzer()

    async def main():
        document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=analyzer, source_path=path)
        app.notes = []
        original_notify = app.notify
        app.notify = lambda message, **kw: (app.notes.append(message),
                                            original_notify(message, **kw))
        async with app.run_test(size=(120, 36)) as pilot:
            await settle(app, pilot)
            await test(app, pilot, analyzer)
    asyncio.run(main())


async def settle(app, pilot):
    """Wait until the analysis worker has finished (it may be restarted by Ctrl+R)."""
    await app.workers.wait_for_complete()
    await pilot.pause()


# --- re-analysis --------------------------------------------------------------
def test_ctrl_r_reanalyzes_a_stale_chunk_with_the_new_context():
    async def check(app, pilot, analyzer):
        await pilot.press("a")                                 # accept in chunk 0
        await pilot.pause()
        assert app.document.stale_chunks() == [1]
        assert "↻" in side_text(app)
        await pilot.press("ctrl+r")
        await settle(app, pilot)
        assert app.document.stale_chunks() == []
        context, target = analyzer.calls[-1]
        assert target == P2 and context.startswith("The results show that")
        assert "↻" not in side_text(app)
    run(check)


def test_ctrl_r_retries_a_failed_chunk():
    analyzer = Analyzer()
    analyzer.fail_on = {P2}

    async def check(app, pilot, analyzer):
        assert app.document.chunks[1].state == "error"
        assert "reanalyze" in [action for action, _, _ in app.available()]
        analyzer.fail_on = set()
        await pilot.press("ctrl+r")
        await settle(app, pilot)
        assert app.document.chunks[1].state == "has_suggestions"
        assert not app.command_states()["reanalyze"][0]        # nothing left to do
    run(check, analyzer=analyzer)


def test_reanalysis_keeps_decisions_and_warns_about_lost_corrections():
    async def check(app, pilot, analyzer):
        await pilot.press("a")                                 # chunk 0 accepted
        await pilot.press("a")                                 # chunk 1 accepted
        await pilot.pause()
        assert app.document.stale_chunks() == [1]              # its context changed
        analyzer.forget = {"experiments was"}                  # the model changes its mind
        await pilot.press("ctrl+r")
        await settle(app, pilot)
        assert "Our experiments was" in app.document.corrected_text()
        assert any(n.startswith("Line 3 analyzed again: 1 applied") and "no longer proposed" in n
                   for n in app.notes)
        assert app.document.suggestions[app.document.chunks[0].suggestion_ids[0]].state \
            == "accepted"                                      # chunk 0 untouched
    run(check)


# --- save -------------------------------------------------------------------------
def test_save_without_problems_writes_the_corrected_file(tmp_path):
    source = tmp_path / "thesis.md"
    source.write_text(SOURCE, encoding="utf-8")

    async def check(app, pilot, analyzer):
        await pilot.press("a", "a", "ctrl+r")                  # decide all, re-analyze stale
        await settle(app, pilot)
        assert app.open_problems() == []
        await pilot.press("s")
        await pilot.pause()
        saved = tmp_path / "thesis.corrected.md"
        assert saved.read_text(encoding="utf-8") == app.document.corrected_text()
        assert source.read_text(encoding="utf-8") == SOURCE    # original never modified
        assert not app.has_unsaved_changes
    run(check, path=source)


def test_save_with_open_problems_asks_first(tmp_path):
    source = tmp_path / "thesis.md"
    saved = tmp_path / "thesis.corrected.md"

    async def check(app, pilot, analyzer):
        await pilot.press("a")                                 # chunk 1: stale + pending
        await pilot.press("s")
        await pilot.pause()
        assert isinstance(app.screen, ChoiceScreen)
        await pilot.press("c")                                 # cancel
        await pilot.pause()
        assert not isinstance(app.screen, ChoiceScreen) and not saved.exists()
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("S")                                 # save anyway (Caps Lock too)
        await pilot.pause()
        assert saved.exists()
    run(check, path=source)


def test_save_dialog_can_start_the_reanalysis(tmp_path):
    async def check(app, pilot, analyzer):
        await pilot.press("a", "s")
        await pilot.pause()
        await pilot.press("r")
        await settle(app, pilot)
        assert app.document.stale_chunks() == []
        assert not (tmp_path / "thesis.corrected.md").exists()
    run(check, path=tmp_path / "thesis.md")


def test_commands_behind_a_dialog_are_disabled(tmp_path):
    """Textual itself blocks the app's key bindings while a modal screen is open;
    this test guards that behaviour (e.g. after a Textual update)."""
    async def check(app, pilot, analyzer):
        await pilot.press("s")                                 # pending suggestions -> dialog
        await pilot.pause()
        await pilot.press("a")                                 # must NOT accept behind it
        await pilot.pause()
        assert all(s.state == "pending" for s in app.document.suggestions.values())
    run(check, path=tmp_path / "thesis.md")


def test_a_text_without_a_file_has_nothing_to_save():
    async def check(app, pilot, analyzer):
        await pilot.press("s")
        await pilot.pause()
        assert not isinstance(app.screen, ChoiceScreen)
        assert any("no file" in n for n in app.notes)
    run(check)


# --- quit ---------------------------------------------------------------------------
def test_quit_without_changes_exits_at_once(tmp_path):
    async def check(app, pilot, analyzer):
        await pilot.press("q")
        await pilot.pause()
        assert app._exit
    run(check, path=tmp_path / "thesis.md")


def test_quit_with_unsaved_changes_asks(tmp_path):
    saved = tmp_path / "thesis.corrected.md"

    async def check(app, pilot, analyzer):
        await pilot.press("a", "q")
        await pilot.pause()
        assert isinstance(app.screen, ChoiceScreen)
        await pilot.press("c")                                 # cancel: still running
        await pilot.pause()
        assert not app._exit
        await pilot.press("q")
        await pilot.pause()
        await pilot.press("s")                                 # save and quit
        await pilot.pause()
        assert saved.exists() and app._exit
    run(check, path=tmp_path / "thesis.md")


def test_undoing_everything_means_nothing_to_save(tmp_path):
    async def check(app, pilot, analyzer):
        await pilot.press("a", "u", "q")
        await pilot.pause()
        assert app._exit                                       # no dialog
    run(check, path=tmp_path / "thesis.md")
