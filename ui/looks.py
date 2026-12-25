"""Visual styles ("looks") of the interface (D-47).

A look changes only the appearance: surfaces, borders, buttons, titles and
selection. The position of the blocks (D-09, D-15) and the meaning of the
highlight colours (D-45) are the same in every look.

Each look has:
- a dark and a light Textual theme (colours of the interface);
- CSS rules, scoped to the look with the class `look-<name>` on the App, so
  the rules of one look never affect another;
- an icon for the header.

The highlight palette (red / green / yellow / blue, D-45) and the muted colours
of the markup (D-73) depend only on the mode: tones for dark backgrounds and
darker tones for light backgrounds.

The look and the mode are chosen in the configuration ([ui] look, mode).
"""

import re
from dataclasses import dataclass

from textual.theme import Theme

DEFAULT_LOOK = "cards"
MODES = ("dark", "light")

# Highlight palette (D-45): same meaning in every look, tones per mode. In the
# single text pane (D-67) the current suggestion is red while its original words
# are in the text, green once its new words are, blue if it was ignored.
HIGHLIGHT = {
    "dark": {
        "current_original": "bold #ffffff on #c0392b",  # current, original words
        "current_applied": "bold #000000 on #5fb35f",   # current, new words
        "pending": "underline #e5c07b",               # not decided yet
        "accepted": "strike #e06c75",                 # words replaced by a decision
        "applied": "#98c379",                         # words inserted by a decision
        "kept": "#61afef",                            # ignored: kept as written
        "current_kept": "bold #ffffff on #2f6fb0",    # current, ignored
    },
    "light": {
        "current_original": "bold #ffffff on #c0392b",
        "current_applied": "bold #ffffff on #2e7d32",
        "pending": "underline #a87400",
        "accepted": "strike #c0392b",
        "applied": "bold #2e7d32",
        "kept": "#1565c0",
        "current_kept": "bold #ffffff on #1565c0",
    },
}

# Markup of the source view (D-73): muted, so that the errors stay dominant.
SYNTAX = {
    "dark": {
        "heading": "bold #7fb0b0", "markup": "#5f6b7a", "command": "#8a7f9e",
        "math": "#8f8a70", "code": "#7f8896", "comment": "italic #66707d",
    },
    "light": {
        "heading": "bold #2f6b6b", "markup": "#98a0aa", "command": "#7a6a94",
        "math": "#7d7550", "code": "#6f7782", "comment": "italic #8d949d",
    },
}


@dataclass(frozen=True)
class Look:
    name: str
    description: str
    icon: str        # header icon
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


LOOKS: dict[str, Look] = {}


def _add(look: Look) -> None:
    LOOKS[look.name] = look


# ── cards: floating cards on a darker background, blue accent ──
_add(Look(
    name="cards", description="floating cards, blue accent",
    icon="◆",
    dark=_theme("cards", True, primary="#5b8def", secondary="#8b95a7", accent="#5b8def",
                foreground="#e6e9ef", background="#121418", surface="#1b1e25",
                panel="#242833", success="#5fb35f", warning="#e5c07b", error="#e06c75"),
    light=_theme("cards", False, primary="#2f6fe4", secondary="#6b7280", accent="#2f6fe4",
                 foreground="#1f2430", background="#eceef3", surface="#ffffff",
                 panel="#f3f4f7", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $background; color: $foreground; text-style: bold; height: 1; }
    #menubar { background: $background; padding: 0 2; }
    #menubar .menu-title { color: $foreground 80%; }
    #menubar .menu-title:hover, #menubar .menu-title.-open { background: $primary; color: #ffffff; }
    #body { padding: 1 2 0 2; }
    #summary, #review { background: $surface; border: round $foreground 10%;
        border-title-color: $foreground 50%; border-title-style: bold; }
    #summary { margin-right: 1; padding: 0 1; }
    #summary > .option-list--option-highlighted { background: $primary 25%; }
    #titles { color: $foreground 50%; text-style: bold; }
    #text > .review--cursor { background: $primary 7%; }
    #commands { background: $background; margin: 0 2; }
    """))

# ── linear: near-black / white, hairline borders, violet accent ──
_add(Look(
    name="linear", description="quiet and minimal, hairline borders, violet accent",
    icon="◇",
    dark=_theme("linear", True, primary="#8b7cf6", secondary="#8a8f98", accent="#8b7cf6",
                foreground="#e2e4e9", background="#0e0f12", surface="#141519",
                panel="#1c1d22", success="#5fb35f", warning="#e5c07b", error="#e06c75"),
    light=_theme("linear", False, primary="#5e4bd8", secondary="#6b6f76", accent="#5e4bd8",
                 foreground="#1b1c1f", background="#fbfbfc", surface="#ffffff",
                 panel="#f1f1f4", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $background; color: $foreground 80%; height: 1; }
    #menubar { background: $background; padding: 0 2; }
    #menubar .menu-title:hover, #menubar .menu-title.-open { background: $panel; color: $primary; }
    #body { padding: 1 2 0 2; }
    #summary, #review { background: $surface; border: round $foreground 8%;
        border-title-color: $foreground 60%; }
    #summary { margin-right: 1; padding: 0 1; }
    #summary > .option-list--option-highlighted { background: $panel; text-style: bold; }
    #titles { color: $foreground 60%; }
    #text > .review--cursor { background: $panel; }
    #commands { background: $background; margin: 0 2; }
    """))

# ── paper: warm editorial tones, no frames around the texts ──
_add(Look(
    name="paper", description="warm editorial tones, no frames around the texts",
    icon="¶",
    dark=_theme("paper", True, primary="#d98e48", secondary="#a39e93", accent="#d98e48",
                foreground="#e8e4dc", background="#1f1d1a", surface="#1f1d1a",
                panel="#2a2724", success="#8fbf6f", warning="#e5c07b", error="#e07a6a"),
    light=_theme("paper", False, primary="#b5622a", secondary="#7a756c", accent="#b5622a",
                 foreground="#2b2925", background="#faf8f3", surface="#faf8f3",
                 panel="#efebe2", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $background; color: $foreground; text-style: bold; height: 1; }
    #menubar { background: $panel; padding: 0 1; margin: 0 2; }
    #menubar .menu-title:hover, #menubar .menu-title.-open { background: $primary; color: $background; }
    #body { padding: 1 2 0 2; }
    #summary { border: none; border-right: vkey $foreground 12%; background: $background;
               border-title-color: $primary; padding: 0 1; }
    #summary > .option-list--option-highlighted { background: $panel; color: $primary;
                                                  text-style: bold; }
    #review { border: none; border-top: hkey $foreground 12%; padding: 0 2;
              background: $background; border-title-color: $primary; border-title-style: bold; }
    #titles { color: $primary; }
    #text > .review--cursor { background: $panel 70%; }
    #commands { background: $panel; margin: 0 2; }
    """))

# ── glass: everything tinted with the accent, rounded accent borders ──
_add(Look(
    name="glass", description="tinted surfaces, rounded accent borders, teal accent",
    icon="✦",
    dark=_theme("glass", True, primary="#3fb6c6", secondary="#94a3b8", accent="#3fb6c6",
                foreground="#e5edf2", background="#0f1a20", surface="#13232b",
                panel="#1a2f39", success="#5fb35f", warning="#e5c07b", error="#e06c75"),
    light=_theme("glass", False, primary="#0e7c8b", secondary="#5b6b78", accent="#0e7c8b",
                 foreground="#14262e", background="#e8f3f5", surface="#f7fbfc",
                 panel="#d6eaee", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $panel; color: $foreground; text-style: bold; height: 1; }
    #menubar { background: $panel; padding: 0 2; }
    #menubar .menu-title:hover, #menubar .menu-title.-open { background: $primary; color: $background; }
    #body { padding: 1 2 0 2; }
    #summary, #review { background: $surface; border: round $primary 30%;
        border-title-color: $primary; border-title-style: bold; border-title-align: center; }
    #summary { margin-right: 1; padding: 0 1; }
    #summary > .option-list--option-highlighted { background: $primary 40%; }
    #titles { color: $primary; }
    #text > .review--cursor { background: $primary 10%; }
    #commands { background: $panel; }
    """))

# ── studio: macOS-like, tinted sidebar (source list) next to a white page ──
_add(Look(
    name="studio", description="macOS-like: tinted sidebar, plain page",
    icon="●",
    dark=_theme("studio", True, primary="#0a84ff", secondary="#98989d", accent="#0a84ff",
                foreground="#f2f2f7", background="#1c1c1e", surface="#232326",
                panel="#2c2c2e", success="#5fb35f", warning="#e5c07b", error="#ff6961"),
    light=_theme("studio", False, primary="#007aff", secondary="#8e8e93", accent="#007aff",
                 foreground="#1c1c1e", background="#f2f2f7", surface="#ffffff",
                 panel="#e5e5ea", success="#2e7d32", warning="#a87400", error="#c0392b"),
    css="""
    Header { background: $panel; color: $foreground; text-style: bold; height: 1; }
    #menubar { background: $panel; padding: 0 1; }
    #menubar .menu-title:hover, #menubar .menu-title.-open { background: $primary; color: #ffffff; }
    #summary { background: $panel; border: none; padding: 1 1 0 1;
               border-right: vkey $foreground 8%; border-title-color: $foreground 60%; }
    #summary > .option-list--option-highlighted { background: $primary 45%; }
    #review { background: $surface; border: round $foreground 10%; padding: 0 1;
              margin: 0 1; border-title-align: center; border-title-color: $foreground 60%; }
    #titles { color: $foreground 60%; }
    #text > .review--cursor { background: $primary 9%; }
    #commands { background: $panel; }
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
