"""Service for rendering markdown documentation files with design system extensions."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import markdown as markdown_lib
from django.conf import settings
from django.utils.safestring import mark_safe
from markdown.extensions import Extension
from markdown.preprocessors import Preprocessor

from dj_design_system.services import config as config_service
from dj_design_system.services.markdown_canvas import CanvasExtension
from dj_design_system.services.markdown_links import RelativeLinksExtension
from dj_design_system.types import ColorScheme


if TYPE_CHECKING:
    from dj_design_system.types import Theme


class LooseListPreprocessor(Preprocessor):
    """Ensure Markdown lists immediately following a paragraph parse as lists.

    Python-Markdown requires a blank line before a bulleted or numbered list
    after a paragraph. Outside fenced code blocks (`` ``` `` or ``~~~``), this
    preprocessor inserts an empty line before a list item when the previous line
    is a non-list, non-structural prose line.
    """

    LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
    FENCE_START_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")
    HORIZONTAL_RULE_RE = re.compile(r"^[-*_ ]{3,}$")

    def _needs_preceding_blank_line(self, *, prev_line: str) -> bool:
        prev_stripped = prev_line.strip()
        if not prev_stripped:
            return False
        if prev_line.startswith(("  ", "\t")):
            return False
        if self.LIST_ITEM_RE.match(prev_line):
            return False
        if prev_stripped.startswith(("#", "|", ">", "```", "~~~")):
            return False
        if prev_stripped.endswith("|"):
            return False
        return not self.HORIZONTAL_RULE_RE.match(prev_stripped)

    def run(self, lines: list[str]) -> list[str]:
        """Insert blank lines before loose lists outside fenced code blocks."""
        new_lines: list[str] = []
        in_fence = False
        fence_char = ""
        fence_length = 0

        for line in lines:
            fence_match = self.FENCE_START_RE.match(line)
            if not in_fence and fence_match:
                marker = fence_match.group(1)
                in_fence = True
                fence_char = marker[0]
                fence_length = len(marker)
                new_lines.append(line)
                continue

            if in_fence:
                if fence_match:
                    marker = fence_match.group(1)
                    trailing = line[fence_match.end() :].strip()
                    if (
                        marker[0] == fence_char
                        and len(marker) >= fence_length
                        and not trailing
                    ):
                        in_fence = False
                        fence_char = ""
                        fence_length = 0
                new_lines.append(line)
                continue

            if (
                new_lines
                and self.LIST_ITEM_RE.match(line)
                and self._needs_preceding_blank_line(prev_line=new_lines[-1])
            ):
                new_lines.append("")

            new_lines.append(line)

        return new_lines


class LooseListExtension(Extension):
    """Python-Markdown extension registering ``LooseListPreprocessor``."""

    def extendMarkdown(self, md: markdown_lib.Markdown) -> None:
        """Register the loose-list preprocessor with Python-Markdown."""
        md.preprocessors.register(LooseListPreprocessor(md), "loose_lists", 26)


def render_markdown_doc(
    file_path: Path,
    app_label: str = "",
    theme_dict: Theme | dict[str, Any] | None = None,
    color_scheme: ColorScheme | str = ColorScheme.LIGHT,
) -> str:
    """Render a markdown file to HTML with gallery extensions and syntax highlighting."""
    if not file_path or not file_path.is_file():
        return ""
    content = file_path.read_text(encoding="utf-8")

    resolved_color_scheme = (
        color_scheme
        if isinstance(color_scheme, ColorScheme)
        else (
            ColorScheme.DARK
            if str(color_scheme).lower() == "dark"
            else ColorScheme.LIGHT
        )
    )

    extensions: list = [
        CanvasExtension(
            app_label=app_label,
            debug=settings.DEBUG,
            theme_dict=theme_dict,
            color_scheme=resolved_color_scheme,
        ),
        RelativeLinksExtension(current_file_path=file_path),
        LooseListExtension(),
        "sane_lists",
        "fenced_code",
        "tables",
        "toc",
    ]
    extension_configs: dict = {}
    style = config_service.get_gallery_settings().codehilite_style
    if style:
        extensions.append("codehilite")
        extension_configs["codehilite"] = {
            "css_class": "gallery-highlight",
            "noclasses": False,
            "pygments_style": style,
        }
    return mark_safe(
        markdown_lib.markdown(
            text=content,
            extensions=extensions,
            extension_configs=extension_configs,
        )
    )
