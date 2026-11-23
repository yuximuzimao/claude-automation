"""Recognize and dismiss the QQ level-up overlay without reading the level."""
from pathlib import Path

from anchor_locator import load_gray, normalized_cross_correlation


ASSETS = Path(__file__).resolve().parents[1] / 'assets/ui/level-up'
TITLE_REGION = (173, 334, 431, 411)
# The existing user-confirmed dismiss point, with a small blank-area check.
BLANK_REGION = (293, 973, 308, 988)
DISMISS_POINT = (300, 980)
THRESHOLD = 0.90


def has_level_up_title(capture):
    scores = normalized_cross_correlation(capture(TITLE_REGION), load_gray(ASSETS / 'qq-title.png'))
    return scores is not None and scores.max() >= THRESHOLD


def dismiss_level_up(capture, click):
    """Identify the overlay by its title and verify it disappears after one click."""
    if not has_level_up_title(capture):
        return False
    blank = capture(BLANK_REGION)
    if blank.max() - blank.min() > 28:
        raise ValueError('QQ_LEVEL_UP_DISMISS_POINT_NOT_BLANK')
    click(DISMISS_POINT, 650)
    if has_level_up_title(capture):
        raise ValueError('QQ_LEVEL_UP_DISMISS_NOT_CONFIRMED')
    return True
