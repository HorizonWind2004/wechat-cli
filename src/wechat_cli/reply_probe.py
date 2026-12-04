#!/usr/bin/env python3
"""Watch one local WeChat chat and print rule decisions. Requires wxexport."""

import argparse
import ctypes
import hashlib
import hmac
import json
import math
import os
import re
import select
import sqlite3
import struct
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Util.strxor import strxor
from ._wxexport.decrypt import _wal_cksum
from ._wxexport.keys.utils import get_key_info
from ._wxexport.msgparse import decode_content
from ._wxexport.sqlcipher import (
    HMAC_SZ, IV_SZ, PAGE_SZ, RESERVE_SZ, SALT_SZ,
    compute_page_hmac, decrypt_page, derive_mac_key, page1_hmac_ok,
)

PAGE_PAYLOAD = PAGE_SZ - RESERVE_SZ
EMPTY_RESERVE = bytes(RESERVE_SZ)
WAL_HEADER = 32
WAL_FRAME = 24 + PAGE_SZ
SCAN_PAGES = 128
PAGE_TAG = struct.Struct(f"{PAGE_SZ - HMAC_SZ}x{HMAC_SZ}s")


class CommonCryptoECB:
    """Use macOS's hardware AES backend for the bulk page decryption."""

    def __init__(self, key):
        self.library = ctypes.CDLL("/usr/lib/system/libcommonCrypto.dylib")
        self.crypt = self.library.CCCrypt
        self.crypt.argtypes = [
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        self.crypt.restype = ctypes.c_int32
        self.key = key
        self.output = None

    def decrypt(self, data):
        if self.output is None or len(self.output) < len(data):
            self.output = ctypes.create_string_buffer(len(data))
        written = ctypes.c_size_t()
        # kCCDecrypt=1, kCCAlgorithmAES=0, kCCOptionECBMode=2; no padding.
        status = self.crypt(1, 0, 2, self.key, len(self.key), None,
                            data, len(data), self.output, len(self.output),
                            ctypes.byref(written))
        if status != 0 or written.value != len(data):
            raise RuntimeError("The macOS AES backend could not decrypt a page batch")
        return ctypes.string_at(self.output, written.value)


def base_cipher(key):
    if sys.platform == "darwin":
        try:
            return CommonCryptoECB(key)
        except (OSError, AttributeError):
            pass  # Keep the portable implementation when CommonCrypto is unavailable.
    return AES.new(key, AES.MODE_ECB)


class UnstableSnapshot(Exception):
    pass


def signature(path):
    try:
        value = path.stat()
    except FileNotFoundError:
        return None
    return value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def key_for(keys, relative_path):
    entry = get_key_info(keys, relative_path)
    if entry is None:
        raise ValueError(f"No existing key for {relative_path}")
    return bytes.fromhex(entry["enc_key"])


@dataclass
class WalState:
    inode: int
    header: bytes
    end: int
    checksum: tuple
    page_count: int
    pages: dict


def read_wal(path, stamp, previous, mac_key):
    if stamp is None or stamp[1] == 0:
        return None

    with path.open("rb") as stream:
        header = stream.read(WAL_HEADER)
        if len(header) != WAL_HEADER:
            raise UnstableSnapshot("The WAL header is incomplete")
        magic, version, page_size, _, salt_a, salt_b, first, second = struct.unpack(">8I", header)
        if (magic not in (0x377F0682, 0x377F0683) or version != 3007000 or page_size != PAGE_SZ
                or _wal_cksum(0, 0, header[:24], magic & 1) != (first, second)):
            raise UnstableSnapshot("The WAL header failed validation")

        same_generation = (
            previous is not None and previous.inode == stamp[0]
            and previous.header == header and previous.end <= stamp[1]
        )
        if same_generation and previous.end > WAL_HEADER:
            # The last committed frame must still be present before trusting its prefix.
            stream.seek(previous.end - WAL_FRAME + 16)
            same_generation = stream.read(8) == struct.pack(">II", *previous.checksum)
        if same_generation:
            state = previous
            stream.seek(state.end)
        else:
            state = WalState(stamp[0], header, WAL_HEADER, (first, second), 0, {})
            stream.seek(WAL_HEADER)

        checksum = state.checksum
        pages = state.pages.copy()
        pending = {}
        end, committed, page_count = state.end, state.checksum, state.page_count
        while len(frame := stream.read(WAL_FRAME)) == WAL_FRAME:
            page_no, new_size, frame_a, frame_b, check_a, check_b = struct.unpack_from(
                ">6I", frame
            )
            if not page_no or (frame_a, frame_b) != (salt_a, salt_b):
                break  # Frames from a previous generation can remain in the file.
            page = frame[24:]
            checksum = _wal_cksum(*checksum, frame[:8], magic & 1)
            checksum = _wal_cksum(*checksum, page, magic & 1)
            if checksum != (check_a, check_b):
                break  # Ignore a torn or unfinished tail.
            pending[page_no] = page
            if new_size:
                for number, payload in pending.items():
                    if number <= new_size:
                        check_page(mac_key, payload, number)
                        pages[number] = payload
                if new_size < page_count:
                    pages = {number: data for number, data in pages.items() if number <= new_size}
                pending.clear()
                end, committed, page_count = stream.tell(), checksum, new_size
        return WalState(stamp[0], header, end, committed, page_count, pages)


def check_page(mac_key, page, number):
    if not hmac.compare_digest(compute_page_hmac(mac_key, page, number), page[-HMAC_SZ:]):
        raise UnstableSnapshot("A committed WAL page failed authentication")


def decode_base_batch(cipher, block):
    """Decode regular SQLCipher pages with one AES operation per batch."""
    page_offsets = range(0, len(block), PAGE_SZ)
    # Decrypt the reserve blocks too, then discard them. Keeping the whole input
    # avoids copying every page's ciphertext into another contiguous buffer.
    feedback = b"".join(
        block[offset + PAGE_PAYLOAD:offset + PAGE_PAYLOAD + IV_SZ]
        + block[offset:offset + PAGE_SZ - IV_SZ] for offset in page_offsets
    )
    decoded = strxor(cipher.decrypt(block), feedback)
    return b"".join(
        decoded[offset:offset + PAGE_PAYLOAD] + EMPTY_RESERVE
        for offset in page_offsets
    )


@dataclass
class ReplicaState:
    signatures: tuple
    base_tags: tuple
    page_one: bytes
    wal: WalState | None
    visible_pages: int


class Replica:
    def __init__(self, encrypted, plain, key):
        self.encrypted = encrypted
        self.wal = encrypted.with_name(encrypted.name + "-wal")
        self.plain = plain
        self.key = key
        self.state = None

    def signatures(self):
        return signature(self.encrypted), signature(self.wal)

    def refresh(self):
        before = self.signatures()
        if before[0] is None:
            raise UnstableSnapshot("The database file is absent")
        old = self.state
        if old is not None and old.signatures == before:
            return None
        if before[0][1] < PAGE_SZ or before[0][1] % PAGE_SZ:
            raise UnstableSnapshot("The database has an incomplete page")
        base_count = before[0][1] // PAGE_SZ
        base_changed = old is None or old.signatures[0] != before[0]
        with self.encrypted.open("rb") as base:
            page_one = base.read(PAGE_SZ) if base_changed else old.page_one
            if (old is None or page_one != old.page_one) and not page1_hmac_ok(self.key, page_one):
                if before != self.signatures():
                    raise UnstableSnapshot("The database header changed during key validation")
                raise ValueError("The stored key no longer authenticates the database")
            if old is not None and (
                old.signatures[0][0] != before[0][0] or page_one[:SALT_SZ] != old.page_one[:SALT_SZ]
            ):
                old = None
            mac_key = derive_mac_key(self.key, page_one[:SALT_SZ])
            try:
                wal = (old.wal if old is not None and old.signatures[1] == before[1]
                       else read_wal(self.wal, before[1], old.wal if old else None, mac_key))
                visible = wal.page_count if wal is not None and wal.page_count else base_count
                overlay = wal.pages if wal is not None else {}
                if old is None:
                    self.state = None
                    tags = self.write_base(base, page_one, base_count)
                    changes = overlay.copy()
                else:
                    old_overlay = old.wal.pages if old.wal is not None else {}
                    changes = {number: page for number, page in overlay.items()
                               if number > old.visible_pages or old_overlay.get(number) != page}
                    restore = old_overlay.keys() - overlay.keys()
                    tags = (self.read_base_changes(base, old, base_count, visible, overlay, changes)
                            if base_changed else old.base_tags)
                    restore |= set(range(old.visible_pages + 1, min(visible, base_count) + 1))
                    for number in restore:
                        if number <= min(visible, base_count) and number not in overlay and number not in changes:
                            base.seek((number - 1) * PAGE_SZ)
                            changes[number] = base.read(PAGE_SZ)
            except FileNotFoundError as error:
                raise UnstableSnapshot("The WAL rotated while it was being read") from error

        if before != self.signatures():
            raise UnstableSnapshot("WeChat wrote to the files during the read")

        self.state = None
        with self.plain.open("r+b") as replica:
            os.chmod(self.plain, 0o600)
            for number, page in changes.items():
                if number <= visible:
                    replica.seek((number - 1) * PAGE_SZ)
                    replica.write(decrypt_page(self.key, page, number))
            replica.truncate(visible * PAGE_SZ)
        self.state = ReplicaState(before, tags, page_one, wal, visible)
        return "full" if old is None else "checkpoint" if base_changed else "wal"

    def write_base(self, source, page_one, count):
        tags = [page_one[-HMAC_SZ:]]
        source.seek(PAGE_SZ)
        cipher = base_cipher(self.key)
        with self.plain.open("wb") as replica:
            os.chmod(self.plain, 0o600)
            replica.write(decrypt_page(self.key, page_one, 1))
            for block in self.base_blocks(source, 2, count):
                tags.extend(tag for tag, in PAGE_TAG.iter_unpack(block))
                replica.write(decode_base_batch(cipher, block))
        return tuple(tags)

    @staticmethod
    def base_blocks(source, first, count):
        for number in range(first, count + 1, SCAN_PAGES):
            size = min(SCAN_PAGES, count - number + 1) * PAGE_SZ
            block = source.read(size)
            if len(block) != size:
                raise UnstableSnapshot("The database was truncated during the read")
            yield block

    def read_base_changes(self, source, old, count, visible, overlay, changes):
        tags = []
        source.seek(0)
        number = 0
        for block in self.base_blocks(source, 1, count):
            block_tags = tuple(tag for tag, in PAGE_TAG.iter_unpack(block))
            # Most checkpoint blocks are unchanged. Compare their tag tuples in
            # native code before checking individual pages in the changed blocks.
            if block_tags != old.base_tags[number:number + len(block_tags)]:
                for index, tag in enumerate(block_tags, start=number):
                    if (index < visible and index + 1 not in overlay
                            and (index >= len(old.base_tags) or tag != old.base_tags[index])):
                        offset = (index - number) * PAGE_SZ
                        changes[index + 1] = block[offset:offset + PAGE_SZ]
            tags.extend(block_tags)
            number += len(block_tags)
        return tuple(tags)

    def connect(self):
        return sqlite3.connect(self.plain.as_uri() + "?mode=ro&immutable=1", uri=True)


@contextmanager
def watch_files(replica):
    """Use vnode events when available, with a timed check as a backstop."""
    if not hasattr(select, "kqueue"):
        yield time.sleep
        return
    try:
        queue = select.kqueue()
    except OSError:
        yield time.sleep
        return
    descriptors = {}
    paths = (replica.encrypted.parent, replica.encrypted, replica.wal)

    def wait(timeout):
        for path in paths:
            stamp = signature(path)
            inode = stamp[0] if stamp else None
            existing = descriptors.get(path)
            if existing and existing[0] == inode:
                continue
            if existing:
                os.close(existing[1])
                del descriptors[path]
            if inode is None:
                continue
            try:
                fd = os.open(path, getattr(os, "O_EVTONLY", os.O_RDONLY))
            except OSError:
                continue
            try:
                queue.control([select.kevent(
                    fd, filter=select.KQ_FILTER_VNODE,
                    flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                    fflags=(select.KQ_NOTE_WRITE | select.KQ_NOTE_EXTEND | select.KQ_NOTE_DELETE
                            | select.KQ_NOTE_RENAME | select.KQ_NOTE_ATTRIB),
                )], 0, 0)
            except OSError:
                os.close(fd)
                continue
            descriptors[path] = inode, fd
        queue.control(None, len(paths), timeout)

    try:
        yield wait
    finally:
        for _, fd in descriptors.values():
            os.close(fd)
        queue.close()


def reply_for(text):
    if text is None:
        return "review_media", None
    command = text.strip().casefold()
    if command in {"ping", "/ping"}:
        return "ping", "pong"
    if command in {"你是谁", "你是谁？", "你是codex吗", "你是 codex 吗", "/whoami"}:
        return "identity", "我是 xj 的 Codex。"
    if command == "/help":
        return "help", "可以发 /ping 或 /whoami。"
    return "review_text", None


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def observe(contact, messages, chat, interval, seconds, start_id, verify_text, show_text,
            read_only_group=False):
    for _ in range(3):
        try:
            contact.refresh()
            break
        except UnstableSnapshot:
            time.sleep(interval)
    else:
        raise RuntimeError("Could not read a stable contact database")
    with closing(contact.connect()) as db:
        matches = db.execute(
            """
            SELECT DISTINCT username FROM contact
            WHERE trim(remark)=? OR (coalesce(trim(remark),'')='' AND trim(nick_name)=?)
            """,
            (chat, chat),
        ).fetchall()
    if len(matches) != 1:
        raise ValueError("The requested display name did not resolve uniquely")
    username = matches[0][0]
    is_group = username.endswith("@chatroom")
    if read_only_group and not is_group:
        raise ValueError("--read-only-group requires an exact WeChat group")
    table = "Msg_" + hashlib.md5(username.encode()).hexdigest()

    started = time.monotonic()
    cpu_start = time.process_time()
    deadline = started + seconds
    counts = {"full": 0, "wal": 0, "checkpoint": 0}
    cursor = start_id
    ready = False
    last_error = None
    with watch_files(messages) as wait:
        wait(0)
        while time.monotonic() < deadline:
            try:
                update_start = time.monotonic()
                refresh = messages.refresh()
                if refresh is not None:
                    counts[refresh] += 1
                if refresh is not None or not ready:
                    with closing(messages.connect()) as db:
                        if cursor is None:
                            cursor = db.execute(
                                f'SELECT coalesce(max(local_id), 0) FROM "{table}"'
                            ).fetchone()[0]
                        rows = db.execute(
                            f"""
                            SELECT local_id, server_id, local_type, create_time, Name2Id.user_name,
                                   message_content, WCDB_CT_message_content
                            FROM "{table}"
                            LEFT JOIN Name2Id ON Name2Id.rowid="{table}".real_sender_id
                            WHERE local_id > ? ORDER BY local_id
                            """,
                            (cursor,),
                        ).fetchall()
                    elapsed_ms = round(1000 * (time.monotonic() - update_start))
                    if not ready:
                        emit(event="ready", chat=chat, cursor=cursor, load_ms=elapsed_ms)
                        ready = True
                    for local_id, server_id, kind, timestamp, sender, raw, storage in rows:
                        text = decode_content(raw, storage) if (kind & 0xFFFFFFFF) == 1 else None
                        if is_group:
                            speaker = "群成员"
                            if sender:
                                with closing(contact.connect()) as contact_db:
                                    row = contact_db.execute(
                                        "SELECT nick_name FROM contact WHERE username=? LIMIT 1",
                                        (sender,),
                                    ).fetchone()
                                if row and row[0]:
                                    speaker = row[0]
                            fields = {"text": text} if show_text and text is not None else {}
                            emit(event="group_message", local_id=local_id,
                                 timestamp=timestamp, speaker=speaker,
                                 message_type=kind & 0xFFFFFFFF,
                                 update_ms=elapsed_ms, **fields)
                        elif sender == username:
                            decision, draft = reply_for(text)
                            fields = {"text": text} if show_text else {}
                            emit(event="incoming", local_id=local_id, timestamp=timestamp,
                                 rule=decision, draft=draft, update_ms=elapsed_ms, **fields)
                        elif sender and verify_text and text == verify_text:
                            emit(event="verified_outgoing", local_id=local_id,
                                 server_id_assigned=bool(server_id), update_ms=elapsed_ms)
                        cursor = local_id
                    last_error = None
            except UnstableSnapshot as error:
                last_error = error
            except sqlite3.DatabaseError as error:
                messages.state = None
                last_error = error
            wait(min(interval, max(0, deadline - time.monotonic())))

    if not ready or last_error is not None:
        raise RuntimeError(f"The database watcher did not finish with a stable view: {last_error}")
    emit(event="stopped", full_reads=counts["full"], wal_replays=counts["wal"],
         checkpoint_reads=counts["checkpoint"],
         cpu_seconds=round(time.process_time() - cpu_start, 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path, help="Existing wxexport checkout")
    parser.add_argument("--chat", required=True, help="Exact contact remark or displayed nickname")
    parser.add_argument("--partition", default="message_0.db")
    parser.add_argument("--interval", type=float, default=0.25)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--from-local-id", type=int, help="Replay from this local ID")
    parser.add_argument("--verify-text", help="Recognize one exact already-sent test message")
    parser.add_argument("--show-text", action="store_true", help="Print incoming plain-text messages")
    parser.add_argument("--read-only-group", action="store_true",
                        help="Observe messages in the exact named group; never draft replies")
    parser.add_argument("--scratch-dir", type=Path, help="Parent of the temporary private database copy")
    args = parser.parse_args()
    if not (math.isfinite(args.interval) and math.isfinite(args.seconds)
            and 0 < args.interval < args.seconds):
        parser.error("--seconds must exceed a positive --interval")
    if not re.fullmatch(r"message_\d+\.db", args.partition):
        parser.error("--partition must be a numbered message database")
    if args.scratch_dir is not None:
        args.scratch_dir = args.scratch_dir.expanduser().resolve()
        if not args.scratch_dir.is_dir():
            parser.error("--scratch-dir must be an existing directory")

    project = args.project.expanduser().resolve()
    config = json.loads((project / "config.json").read_text())
    source = Path(config["db_dir"]).expanduser()
    keys_path = project / (config.get("keys_file") or "all_keys.json")
    keys = json.loads(keys_path.read_text())
    contact_path = "contact/contact.db"
    messages_path = "message/" + args.partition
    with tempfile.TemporaryDirectory(prefix="wechat-reply-probe-", dir=args.scratch_dir) as folder:
        cache = Path(folder)
        contact = Replica(source / contact_path, cache / "contact.db", key_for(keys, contact_path))
        messages = Replica(source / messages_path, cache / "messages.db", key_for(keys, messages_path))
        observe(contact, messages, args.chat, args.interval, args.seconds,
                args.from_local_id, args.verify_text, args.show_text,
                args.read_only_group)


if __name__ == "__main__":
    main()
