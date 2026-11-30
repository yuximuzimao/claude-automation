"""Recognize the QQ sweet-potato harvest reward and close it once."""
from pathlib import Path

from anchor_locator import load_gray, normalized_cross_correlation
from farm_home_check import probe_window
from farm_level_up import dismiss_level_up


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets/ui"
WINDOW_HELPER = ROOT / "_sandbox/farm_home_window"
TITLE_REGION = (110, 155, 495, 300)
# 2026-11-27 QQ harvest capture. The icon crop excludes the changing quantity.
REWARD_REGION = (110, 155, 495, 680)
DISMISS_POINT = (300, 850)
BLANK_REGION = (293, 843, 308, 858)


def reward_fields(reply):
    """A confirmed dismissal also establishes a sent click in older receipts."""
    dismissed = reply.get("sweet_potato_reward_dismissed") is True
    return {"sweet_potato_reward_dismissed": dismissed,
            "sweet_potato_reward_click_sent": dismissed or reply.get("sweet_potato_reward_click_sent") is True}


def matches(region, template):
    scores = normalized_cross_correlation(region, load_gray(ASSETS / template))
    return scores is not None and scores.max() >= 0.90


def dismiss_sweet_potato_reward(capture, click, receipt):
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
    receipt["sweet_potato_reward_click_sent"] = True
    if matches(capture(TITLE_REGION), "home/qq-reward-title.png"):
        raise ValueError("QQ_SWEET_POTATO_DISMISS_NOT_CONFIRMED")
    receipt["sweet_potato_reward_dismissed"] = True
    return True


def checked_region(target, capture, rect):
    before = probe_window(WINDOW_HELPER)
    if any(before[key] != target[key] for key in ("window_id", "pid", "owner", "title", "frame")):
        raise ValueError("QQ_REWARD_WINDOW_IDENTITY_CHANGED")
    pixels = capture(rect)
    if probe_window(WINDOW_HELPER) != before:
        raise ValueError("QQ_REWARD_WINDOW_CHANGED_DURING_CAPTURE")
    return pixels


def observe_harvest(target, capture, click, wait, receipt, *, recovery=False):
    """Use the usual level-up check, with a new deadline after each confirmed overlay."""
    def checked(rect):
        return checked_region(target, capture, rect)

    def reward():
        return dismiss_sweet_potato_reward(checked, click, receipt)

    def upgrade():
        if not dismiss_level_up(checked, click):
            return False
        receipt["level_up_dismissals"] += 1
        return True

    if recovery:
        if not reward():
            raise ValueError("QQ_SWEET_POTATO_REWARD_NOT_FOUND")
    else:
        if not wait(lambda: reward() or upgrade()):
            return
        # An upgrade may expose the reward in the opposite order.
        if not receipt["sweet_potato_reward_dismissed"] and not wait(reward):
            return
    wait(upgrade)
