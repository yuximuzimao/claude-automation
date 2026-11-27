"""Recognize the QQ sweet-potato harvest reward and close it once."""
from pathlib import Path

from anchor_locator import load_gray, normalized_cross_correlation


ASSETS = Path(__file__).resolve().parents[1] / "assets/ui"
TITLE_REGION = (110, 155, 495, 300)
# 2026-11-27 QQ harvest capture. The icon crop excludes the changing quantity.
REWARD_REGION = (110, 155, 495, 680)
DISMISS_POINT = (300, 850)
BLANK_REGION = (293, 843, 308, 858)


def matches(region, template):
    scores = normalized_cross_correlation(region, load_gray(ASSETS / template))
    return scores is not None and scores.max() >= 0.90


def dismiss_sweet_potato_reward(capture, click):
    """Require both the reward title and the honey sweet-potato icon."""
    reward = capture(REWARD_REGION)
    if not matches(reward[:145], "home/qq-reward-title.png"):
        return False
    if not matches(reward[330:, 65:320], "harvest/qq-sweet-potato.png"):
        raise ValueError("QQ_HARVEST_REWARD_NOT_RECOGNIZED")
    blank = capture(BLANK_REGION)
    if blank.max() - blank.min() > 28:
        raise ValueError("QQ_SWEET_POTATO_DISMISS_POINT_NOT_BLANK")
    click(DISMISS_POINT, 650)
    if matches(capture(TITLE_REGION), "home/qq-reward-title.png"):
        raise ValueError("QQ_SWEET_POTATO_DISMISS_NOT_CONFIRMED")
    return True
