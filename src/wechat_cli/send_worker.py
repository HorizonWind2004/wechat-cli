#!/usr/bin/env python3
"""Dispatch one approved WeChat draft to one calibrated private conversation.

The caller obtains approval for the exact chat and draft before invoking this
worker. Standard input is one UTF-8 JSON object with `chat` and `draft` fields.
The stdout receipt omits the draft. A dispatched click still requires a
separate outgoing-message check before reporting a message as sent.
"""

import argparse
import fcntl
import json
import math
import os
from pathlib import Path

from .paths import STATE
import re
import subprocess
import sys
import time


MAX_RECORD_BYTES = 128 * 1024
FOCUS_TIMEOUT_SECONDS = 8
SEND_TIMEOUT_SECONDS = 10
MIN_DESKTOP_GAP_SECONDS = 2.0
BOUNDS_KEYS = ("x", "y", "width", "height")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def read_approved_draft(expected_chat):
    payload = sys.stdin.buffer.read(MAX_RECORD_BYTES + 1)
    if len(payload) > MAX_RECORD_BYTES:
        raise ValueError("Draft record exceeds the input limit")
    record = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(record, dict) or set(record) != {"chat", "draft"}:
        raise ValueError("Expected exactly the chat and draft fields")
    if record["chat"] != expected_chat:
        raise ValueError("Approved chat differs from the calibrated window title")
    draft = record["draft"]
    if not isinstance(draft, str) or not draft.strip() or "\x00" in draft:
        raise ValueError("Invalid message text")
    draft.encode("utf-8")
    return draft


def tool_json(arguments):
    result = subprocess.run(
        arguments,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=FOCUS_TIMEOUT_SECONDS,
        check=False,
    )
    payload = json.loads(result.stdout)
    if result.returncode != 0 or not isinstance(payload, dict) or payload.get("success") is not True:
        raise ValueError("Window command did not report success")
    return payload


def verify_and_focus(args):
    peekaboo = str(args.peekaboo)
    inventory = tool_json([peekaboo, "window", "list", "--app", f"PID:{args.pid}", "--json"])
    matches = []
    for window in inventory["data"]["windows"]:
        if window.get("window_id") == args.window_id:
            matches.append(window)
    if len(matches) != 1:
        return False
    window = matches[0]
    if (
        window.get("window_title") != args.chat
        or window.get("is_on_screen") is not True
    ):
        return False
    current = [window["bounds"].get(key) for key in BOUNDS_KEYS]
    if current != args.bounds:
        x, y, w, h = args.bounds
        nx, ny, nw, nh = current
        # The private chat composer stays attached to the lower left.
        # Only rebase the same window with the same vertical layout.
        if nh != h or nw < 350:
            return False
        args.composer = [args.composer[0] + nx - x, args.composer[1] + ny - y]
        args.button = [args.button[0] + nx + nw - x - w, args.button[1] + ny - y]
        args.bounds = current
        if not valid_configuration(args):
            return False

    if args.foreground_only:
        return True
    if args.mouse_focus:
        result = subprocess.run(
            [str(args.sender), "--mouse-focus", str(args.pid), str(args.window_id), args.chat,
             *(str(value) for value in (*args.bounds, *args.composer, *args.button))],
            capture_output=True, timeout=FOCUS_TIMEOUT_SECONDS, check=False,
        )
        return result.returncode == 0 and result.stdout.strip() == b"mouse_focus_verified"

    focus = tool_json([
        peekaboo, "window", "focus", "--window-id", str(args.window_id), "--verify",
        "--focus-timeout", "2s", "--focus-retry-count", "0", "--json",
    ])
    target = focus["target_receipt"]
    return (
        target.get("pid") == args.pid
        and target.get("window_id") == args.window_id
        and focus["data"].get("window_title") == args.chat
    )


def send_once(args, draft, *, alternate_composer=False):
    command = [
        str(args.sender), "--resume-draft" if args.resume_draft else "--send",
        str(args.pid), str(args.window_id), args.chat,
        *(str(value) for value in (*args.bounds, *args.composer, *args.button)), draft,
    ]
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=SEND_TIMEOUT_SECONDS,
            check=False,
        )
    except OSError:
        return "not_dispatched", "sender_could_not_start"
    except (KeyboardInterrupt, subprocess.TimeoutExpired):
        return "dispatch_unknown", "sender_interrupted"

    if result.returncode == 0 and re.fullmatch(rb"send_click_dispatched_ms=[0-9]+\r?\n?", result.stdout):
        return "click_dispatched", "sender_receipt"
    if args.foreground_only and result.returncode == 1 and result.stderr.strip() in {
        b"The intended application is not frontmost.",
        b"The focused window title does not match the target.",
        b"The intended focused window could not be verified.",
    }:
        return "not_dispatched", "target_not_foreground"
    if result.returncode == 1 and result.stderr.strip() == (
        b"The composer already holds text. No send click was dispatched."
    ):
        return "not_dispatched", "composer_occupied"
    if result.returncode == 1 and result.stderr.strip() == (
        b"The original draft is no longer in the composer."
    ):
        return "not_dispatched", "original_draft_missing"
    if result.returncode == 1 and result.stderr.strip() == b"Pointer moved during automated input.":
        return "dispatch_unknown", "pointer_moved_during_input"
    if result.returncode == 1 and result.stderr.strip() == (
        b"Another window covers a calibrated point."
    ):
        if args.resume_draft:
            if not alternate_composer:
                # Try farther right on the same composer row. Swift still verifies
                # occlusion and reads back the exact draft before sending.
                x, _, width, _ = args.bounds
                args.composer = [x + width * 0.62, args.composer[1]]
                if valid_configuration(args):
                    return send_once(args, draft, alternate_composer=True)
            return "not_dispatched", "window_covered"
        return "dispatch_unknown", "window_covered"
    if result.returncode == 1 and result.stderr.strip() in {
        b"A clipboard flavor could not be preserved. Clipboard unchanged.",
        b"A multi-item clipboard could not be preserved completely. Clipboard unchanged.",
        b"The clipboard changed while preserving it.",
        b"The clipboard changed while validating its snapshot.",
    }:
        return "not_dispatched", "clipboard_snapshot_blocked"
    return "dispatch_unknown", "sender_did_not_confirm_click"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chat", required=True, help="Exact private conversation window title")
    parser.add_argument("--resume-draft", action="store_true")
    focus = parser.add_mutually_exclusive_group()
    focus.add_argument("--foreground-only", action="store_true", help="Never focus or raise a window")
    focus.add_argument("--mouse-focus", action="store_true", help="Focus by clicking the visible title bar")
    parser.add_argument("--sender", required=True, type=Path, help="Absolute path to the Swift sender binary")
    parser.add_argument("--peekaboo", type=Path, default=Path("/opt/homebrew/bin/peekaboo"))
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--window-id", required=True, type=int)
    parser.add_argument("--bounds", required=True, nargs=4, type=float, metavar=("X", "Y", "WIDTH", "HEIGHT"))
    parser.add_argument("--composer", required=True, nargs=2, type=float, metavar=("X", "Y"))
    parser.add_argument("--button", required=True, nargs=2, type=float, metavar=("X", "Y"))
    return parser.parse_args()


def valid_configuration(args):
    if (
        not args.chat.strip()
        or "\x00" in args.chat
        or "\n" in args.chat
        or "\r" in args.chat
        or args.chat.endswith("@chatroom")
        or not 0 < args.pid < 2**31
        or not 0 < args.window_id < 2**32
        or not all(math.isfinite(value) for value in (*args.bounds, *args.composer, *args.button))
    ):
        return False
    x, y, width, height = args.bounds
    return (
        args.composer != args.button
        and all(x <= point_x < x + width and y <= point_y < y + height
                for point_x, point_y in (args.composer, args.button))
        and all(path.is_absolute() and path.is_file() and os.access(path, os.X_OK)
                for path in (args.sender, args.peekaboo))
    )


def emit(chat, status, reason):
    print(json.dumps({"chat": chat, "status": status, "reason": reason}))
    return {"click_dispatched": 0, "not_dispatched": 1, "dispatch_unknown": 2}[status]


def main():
    args = parse_args()
    if not valid_configuration(args):
        return emit(args.chat, "not_dispatched", "invalid_target_configuration")
    try:
        draft = read_approved_draft(args.chat)
    except (OSError, ValueError):
        return emit(args.chat, "not_dispatched", "invalid_approved_draft_record")
    lock_path = STATE / "desktop-send.lock"
    lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600), "r+b") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return emit(args.chat, "not_dispatched", "desktop_send_busy")
        try:
            last_finished = float(lock.read(64))
        except ValueError:
            last_finished = 0.0
        elapsed = time.monotonic() - last_finished
        # An old monotonic timestamp can be ahead of the clock after a reboot.
        if 0 <= elapsed < MIN_DESKTOP_GAP_SECONDS:
            time.sleep(MIN_DESKTOP_GAP_SECONDS - elapsed)
        try:
            try:
                if not verify_and_focus(args):
                    return emit(args.chat, "not_dispatched", "window_did_not_match_calibration")
            except (AttributeError, KeyError, OSError, TypeError, ValueError, subprocess.TimeoutExpired):
                return emit(args.chat, "not_dispatched", "window_check_failed")
            return emit(args.chat, *send_once(args, draft))
        finally:
            lock.seek(0)
            lock.write(str(time.monotonic()).encode("ascii"))
            lock.truncate()
            lock.flush()



if __name__ == "__main__":
    raise SystemExit(main())
