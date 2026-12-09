"""U4: per-chunk height alignment and synchronized scrolling (D-14, D-48)."""

import asyncio

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from llm.schema import AnalysisResult, Suggestion
from ui.app import EmendatioApp

LONG = "and now the corrected version is much longer than the original one "
SOURCE = ("First paragraph is short.\n\n"
          + "\n\n".join(f"Paragraph {n} has a few words to read. " * 4 for n in range(2, 12))
          + "\n")


def lengthening_analyzer(context, target):
    """One suggestion in the first chunk whose replacement wraps on many lines."""
    found = []
    if target.startswith("First paragraph"):
        found = [Suggestion(original="short", replacement="short " + LONG * 3,
                            category="clarity", severity="style", explanation="Longer.")]
    return AnalysisResult(has_errors=bool(found), suggestions=found), \
        anchor_suggestions(target, found)


def run(test, size=(100, 24)):
    async def main():
        document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=lengthening_analyzer)
        async with app.run_test(size=size) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await test(app, pilot)
    asyncio.run(main())


def heights(app, index):
    return (app.query_one(f"#orig-{index}").size.height,
            app.query_one(f"#corr-{index}").size.height)


def assert_aligned(app):
    for index in range(len(app.document.chunks)):
        left, right = heights(app, index)
        assert left == right, f"chunk {index}: {left} != {right}"


def test_every_chunk_has_the_same_height_in_both_panes():
    async def check(app, pilot):
        assert_aligned(app)
    run(check)


def test_a_longer_correction_grows_both_sides():
    async def check(app, pilot):
        before = heights(app, 0)
        await pilot.press("a")                     # accept the lengthening suggestion
        await pilot.pause()
        after = heights(app, 0)
        assert after[0] == after[1] > before[0]    # the original follows the corrected one
        assert_aligned(app)
        await pilot.press("u")                     # undo: back to the original height
        await pilot.pause()
        assert heights(app, 0) == before
    run(check)


def test_scrolling_one_pane_scrolls_the_other():
    async def check(app, pilot):
        original, corrected = app.query_one("#original"), app.query_one("#corrected")
        assert original.max_scroll_y > 5           # the text is longer than the screen
        original.scroll_to(y=5, animate=False)
        await pilot.pause()
        assert corrected.scroll_y == original.scroll_y == 5
        corrected.scroll_to(y=2, animate=False)
        await pilot.pause()
        assert original.scroll_y == corrected.scroll_y == 2
    run(check)


def test_page_keys_scroll_both_panes_and_keep_the_active_chunk():
    async def check(app, pilot):
        original, corrected = app.query_one("#original"), app.query_one("#corrected")
        await pilot.press("pagedown")
        await pilot.pause()
        assert original.scroll_y > 0
        assert corrected.scroll_y == original.scroll_y
        assert app.active == 0                     # free reading: no chunk change
        await pilot.press("pageup")
        await pilot.pause()
        assert original.scroll_y == corrected.scroll_y == 0
    run(check)


def test_alignment_survives_a_terminal_resize():
    async def check(app, pilot):
        await pilot.press("a")
        await pilot.pause()
        await pilot.resize_terminal(70, 24)        # narrower: every text wraps more
        await pilot.pause()
        await pilot.pause()
        assert_aligned(app)
    run(check)
