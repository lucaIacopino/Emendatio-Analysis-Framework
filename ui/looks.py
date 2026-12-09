"""Visual styles ("looks") of the interface (D-47).

A look changes only the appearance: surfaces, borders, buttons, titles and
selection. The position of the blocks (D-09, D-15) and the meaning of the
highlight colours (D-45) are the same in every look.

Each look has:
- a dark and a light Textual theme (colours of the interface);
- CSS rules, scoped to the look with the class `look-<name>` on the App, so
  the rules of one look never affect another;
- a format for the button labels and an icon for the header.

The highlight palette (red / green / yellow / blue, D-45) depends only on the
mode: tones for dark backgrounds and darker tones for light backgrounds.

The look and the mode are chosen in the configuration ([ui] look, mode).
"""

import re
from dataclasses import dataclass

from textual.theme import Theme

DEFAULT_LOOK = "cards"
MODES = ("dark", "light")

# Highlight palette (D-45): same meaning in every look, tones per mode.
HIGHLIGHT = {
    "dark": {
        "current_left": "bold #ffffff on #c0392b",    # current, original words
        "current_right": "bold #000000 on #5fb35f",   # current, corrected words
        "pending": "underline #e5c07b",               # not decided yet
        "accepted": "strike #e06c75",                 # replaced by a decision (left)
        "applied": "#98c379",                         # inserted by a decision (right)
        "kept": "#61afef",                            # ignored: kept as written (both)
    },
    "light": {
        "current_left": "bold #ffffff on #c0392b",
        "current_right": "bold #ffffff on #2e7d32",
        "pending": "underline #a87400",
        "accepted": "strike #c0392b",
        "applied": "bold #2e7d32",
        "kept": "#1565c0",
    },
}


@dataclass(frozen=True)
class Look:
    name: str
    description: str
    icon: str        # header icon
    label: str       # button label format: {label}, {key}
    css: str         # unscoped rules; scoped() adds the look class
    dark: Theme
    light: Theme

    @property
    def css_class(self) -> str:
        return f"look-{self.name}"

    def theme(self, mode: str) -> Theme:
        return self.dark if mode == "dark" else self.light

    def scoped_css(self) -> str:
        return scoped(self.css, self.css_class)


def scoped(css: str, css_class: str) -> str:
    """Prefix every selector with `App.<css_class>` (a look affects only itself)."""
    def prefix(match: re.Match) -> str:
        selectors = ", ".join(f"App.{css_class} {s.strip()}"
                              for s in match.group(1).split(","))
        return f"{selectors} {{{match.group(2)}}}"
    return re.sub(r"([^{}]+)\{([^{}]*)\}", prefix, css)


def _theme(name: str, dark: bool, **colours) -> Theme:
    return Theme(name=f"emendatio-{name}-{'dark' if dark else 'light'}", dark=dark, **colours)


KEY_DIM = "{label} [$foreground 45%]{key}[/]"        # key in grey after the label

LOOKS: dict[str, Look] = {}


def _add(look: Look) -> None:
    LOOKS[look.name] = look


# ── cards: floating cards, joined (segmented) toolbar, filled primary Accept ──
_add(Look(
    name="cards", description="floating cards, segmented toolbar, blue accent",
    icon="◆", label=KEY_DIM,
    dark=_theme("cards", True, primary="#5b8def", secondary="#8b95a7", accent="#5b8def",
                foreground="#e6e9ef", background="#121418", surface="#1b1e25",
                panel="#242833", success="#5fb35f", warning="#e5c07b", error="#e06c75"),
    light=_theme("cards", False, primary="#2f6fe4", secondary="#6b7280", accent="#2f6fe4",
                 foreground="#1f2430", background="#eceef3", surface="#ffffff",
                 panel="#f3f4f7", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $background; color: $foreground; text-style: bold; height: 1; }
    #toolbar { background: $background; height: 2; padding: 1 2 0 2; }
    #toolbar Button { margin: 0; min-width: 0; padding: 0 0 0 1; background: $surface;
                      color: $foreground; text-style: none; border-right: vkey $background; }
    #toolbar #btn-accept { background: $primary; color: #ffffff; text-style: bold; }
    #toolbar #btn-prev, #toolbar #btn-reanalyze { margin-left: 2; }
    #toolbar Button:disabled { color: $foreground 30%; }
    #body { padding: 1 2 0 2; }
    #sidebar, .pane, #details { background: $surface; border: round $foreground 10%;
        border-title-color: $foreground 50%; border-title-style: bold; }
    #sidebar { width: 14; margin-right: 1; padding: 1 0; }
    #sidebar ListItem { background: $surface; padding: 0 1; margin: 0 1; }
    #sidebar > ListItem.-highlight { background: $primary 25%; }
    .pane { padding: 1 2; margin-right: 1; }
    #corrected { margin-right: 0; }
    .chunk.active { background: $primary 7%; }
    #details { margin: 1 2; height: 8; padding: 0 2; }
    Footer { background: $background; }
    """))

# ── linear: near-black / white, hairline borders, violet accent, text buttons ──
_add(Look(
    name="linear", description="quiet and minimal, hairline borders, violet accent",
    icon="◇", label="{label} [$foreground 55% on $background] {key} [/]",
    dark=_theme("linear", True, primary="#8b7cf6", secondary="#8a8f98", accent="#8b7cf6",
                foreground="#e2e4e9", background="#0e0f12", surface="#141519",
                panel="#1c1d22", success="#5fb35f", warning="#e5c07b", error="#e06c75"),
    light=_theme("linear", False, primary="#5e4bd8", secondary="#6b6f76", accent="#5e4bd8",
                 foreground="#1b1c1f", background="#fbfbfc", surface="#ffffff",
                 panel="#f1f1f4", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $background; color: $foreground 80%; height: 1; }
    #toolbar { background: $background; height: 1; padding: 0 2; margin-top: 1; }
    #toolbar Button { background: $background; color: $foreground; margin-right: 1;
                      min-width: 0; padding: 0; text-style: none; }
    #toolbar #btn-accept { color: $primary; text-style: bold; }
    #toolbar Button:hover { background: $panel; }
    #toolbar Button:disabled { color: $foreground 25%; }
    #body { padding: 1 2 0 2; }
    #sidebar, .pane, #details { background: $surface; border: round $foreground 8%;
        border-title-color: $foreground 60%; }
    #sidebar { width: 13; margin-right: 1; }
    #sidebar ListItem { background: $surface; }
    #sidebar > ListItem.-highlight { background: $panel; text-style: bold;
                                     border-left: outer $primary; }
    .pane { padding: 0 2; margin-right: 1; }
    #corrected { margin-right: 0; }
    .chunk.active { background: $panel; }
    #details { margin: 1 2; height: 8; padding: 0 2; border: round $primary 35%; }
    Footer { background: $background; }
    Footer .footer-key--key { background: $panel; color: $primary; }
    """))

# ── paper: warm editorial tones, no frames around the texts ──
_add(Look(
    name="paper", description="warm editorial tones, no frames around the texts",
    icon="¶", label="{label} [$foreground 40%]{key}[/]",
    dark=_theme("paper", True, primary="#d98e48", secondary="#a39e93", accent="#d98e48",
                foreground="#e8e4dc", background="#1f1d1a", surface="#1f1d1a",
                panel="#2a2724", success="#8fbf6f", warning="#e5c07b", error="#e07a6a"),
    light=_theme("paper", False, primary="#b5622a", secondary="#7a756c", accent="#b5622a",
                 foreground="#2b2925", background="#faf8f3", surface="#faf8f3",
                 panel="#efebe2", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $background; color: $foreground; text-style: bold; height: 1; }
    #toolbar { background: $panel; height: 1; padding: 0 2; margin: 1 2 0 2; }
    #toolbar Button { background: $panel; color: $foreground; margin-right: 1; padding: 0 0 0 1;
                      min-width: 0; text-style: none; }
    #toolbar #btn-accept { background: $primary; color: $background; text-style: bold; }
    #toolbar Button:disabled { color: $foreground 30%; }
    #body { padding: 1 2 0 2; }
    #sidebar { width: 12; border: none; border-right: vkey $foreground 12%;
               background: $background; border-title-color: $primary; }
    #sidebar ListItem { background: $background; }
    #sidebar > ListItem.-highlight { background: $panel; color: $primary; text-style: bold; }
    .pane { border: none; border-top: hkey $foreground 12%; padding: 0 3;
            background: $background; border-title-color: $primary; border-title-style: bold; }
    #original { border-right: vkey $foreground 12%; }
    .chunk.active { background: $panel 70%; }
    #details { margin: 0 2; height: 8; padding: 0 3; background: $panel; border: none;
               border-top: wide $primary 60%; }
    Footer { background: $background; }
    """))

# ── glass: everything tinted with the accent, rounded accent borders ──
_add(Look(
    name="glass", description="tinted surfaces, rounded accent borders, teal accent",
    icon="✦", label=KEY_DIM,
    dark=_theme("glass", True, primary="#3fb6c6", secondary="#94a3b8", accent="#3fb6c6",
                foreground="#e5edf2", background="#0f1a20", surface="#13232b",
                panel="#1a2f39", success="#5fb35f", warning="#e5c07b", error="#e06c75"),
    light=_theme("glass", False, primary="#0e7c8b", secondary="#5b6b78", accent="#0e7c8b",
                 foreground="#14262e", background="#e8f3f5", surface="#f7fbfc",
                 panel="#d6eaee", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $panel; color: $foreground; text-style: bold; height: 1; }
    #toolbar { background: $panel; height: 3; padding: 1 2; }
    #toolbar Button { background: $surface; color: $foreground; margin-right: 1; padding: 0 0 0 1;
                      min-width: 0; text-style: none; }
    #toolbar #btn-accept { background: $primary; color: $background; text-style: bold; }
    #toolbar #btn-reanalyze { margin-left: 2; }
    #toolbar #btn-save { background: $primary 30%; }
    #toolbar Button:disabled { color: $foreground 30%; background: $panel; }
    #body { padding: 1 2 0 2; }
    #sidebar, .pane, #details { background: $surface; border: round $primary 30%;
        border-title-color: $primary; border-title-style: bold; border-title-align: center; }
    #sidebar { width: 14; margin-right: 1; padding: 1 0; }
    #sidebar ListItem { background: $surface; margin: 0 1; padding: 0 1; }
    #sidebar > ListItem.-highlight { background: $primary; color: $background; }
    .pane { padding: 0 2; margin-right: 1; }
    #corrected { margin-right: 0; }
    .chunk.active { background: $primary 10%; }
    #details { margin: 1 2; height: 8; padding: 0 2; background: $panel; }
    Footer { background: $panel; }
    """))

# ── studio: centred segmented toolbar, source-list sidebar, macOS-like ──
_add(Look(
    name="studio", description="macOS-like: centred segmented toolbar, source list",
    icon="●", label=KEY_DIM,
    dark=_theme("studio", True, primary="#0a84ff", secondary="#98989d", accent="#0a84ff",
                foreground="#f2f2f7", background="#1c1c1e", surface="#232326",
                panel="#2c2c2e", success="#5fb35f", warning="#e5c07b", error="#ff6961"),
    light=_theme("studio", False, primary="#007aff", secondary="#8e8e93", accent="#007aff",
                 foreground="#1c1c1e", background="#f2f2f7", surface="#ffffff",
                 panel="#e5e5ea", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $panel; color: $foreground; text-style: bold; height: 1; }
    #toolbar { background: $panel; height: 3; padding: 1 0; align: center top; }
    #toolbar Button { margin: 0; min-width: 0; padding: 0 0 0 1; background: $surface;
                      color: $foreground; text-style: none; border-right: vkey $panel; }
    #toolbar #btn-accept { background: $primary; color: #ffffff; text-style: bold; }
    #toolbar #btn-prev, #toolbar #btn-reanalyze { margin-left: 2; }
    #toolbar Button:disabled { color: $foreground 30%; }
    #sidebar { width: 14; background: $panel; border: none; padding: 1 0;
               border-right: vkey $foreground 8%; }
    #sidebar ListItem { background: $panel; margin: 0 1; padding: 0 1; }
    #sidebar > ListItem.-highlight { background: $primary; color: #ffffff; }
    .pane { background: $surface; border: round $foreground 10%; padding: 0 2;
            margin: 1 1 0 1; border-title-align: center; border-title-color: $foreground 60%; }
    .chunk.active { background: $primary 9%; }
    #details { background: $surface; border: round $foreground 10%; border-left: wide $primary;
               margin: 1 1 0 1; height: 8; padding: 0 2; border-title-color: $foreground 60%; }
    Footer { background: $panel; }
    """))

ALL_CSS = "\n".join(look.scoped_css() for look in LOOKS.values())


class LookError(ValueError):
    """Unknown look or mode in the configuration."""


def resolve_look(name: str | None, mode: str | None) -> tuple[Look, str]:
    """Look and mode from the configuration; case-insensitive, with clear errors."""
    key = (name or DEFAULT_LOOK).strip().lower()
    if key not in LOOKS:
        raise LookError(f"unknown look '{name}'. Available: {', '.join(LOOKS)}.")
    mode_key = (mode or "dark").strip().lower()
    if mode_key not in MODES:
        raise LookError(f"unknown mode '{mode}'. Use 'dark' or 'light'.")
    return LOOKS[key], mode_key
