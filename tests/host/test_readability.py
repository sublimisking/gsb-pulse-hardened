"""Static checks of ui/styles.css: WCAG AA contrast in every theme, no text below 13px."""

import re

import pytest

from host.app import resource

CSS = resource("ui/styles.css").read_text(encoding="utf-8")
THEMES = ("komuta", "kagit", "terminal", "gece")
ACCENTS = ("olive", "brass", "steel", "crimson")


def _rgb(value):
    return [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]


def _luminance(color):
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in color]
    return sum(weight * c for weight, c in zip((0.2126, 0.7152, 0.0722), linear))


def _contrast(a, b):
    low, high = sorted((_luminance(a), _luminance(b)))
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", THEMES)
def test_contrast_is_wcag_aa(theme):
    block = CSS[CSS.index(f'html[data-theme="{theme}"] {{'):]
    block = block[:block.index("}")]
    color = {name: _rgb(value) for name, value in re.findall(r"--([\w-]+): (#[0-9a-f]{6})", block)}
    alpha = {name: float(value) for name, value in re.findall(r"--accent-(\w+)-soft: rgba\([^)]*, ([\d.]+)\)", block)}
    for name in ("bg-canvas", "bg-sidebar", "bg-panel", "bg-elev", "bg-well"):
        ground = color[name]
        for text in ("text-1", "text-2"):
            assert _contrast(color[text], ground) >= 4.5, (name, text)
        assert _contrast(color["border-strong"], ground) >= 3, name
        for accent in ACCENTS:
            text, share = color[f"accent-{accent}-text"], alpha[accent]
            tinted = [g * (1 - share) + a * share for g, a in zip(ground, color[f"accent-{accent}"])]
            assert min(_contrast(text, ground), _contrast(text, tinted)) >= 4.5, (name, accent)
    assert _contrast(color["btn-primary-fg"], color["accent-olive"]) >= 4.5


def test_no_text_below_13px():
    assert min(float(size) for size in re.findall(r"font-size: ([\d.]+)px", CSS)) >= 13
