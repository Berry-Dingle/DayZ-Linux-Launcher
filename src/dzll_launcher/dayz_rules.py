# dayz_rules.py
"""Decode the DayZ mod list carried in an A2S_RULES reply.

The decoder is a port of the UC collector's ``_unescape_rules_blob``,
``parse_rules_packet`` and ``parse_mod_blob`` (the code that produces the
mod lists published in the DZLL server database), and of Forge's
``workshop_id`` filter. Keep the decoding behaviour identical to UC so a
server added by IP gets the same mod list it would get from the database.

``assess_direct_connect_mods`` adds DZLL's stricter Direct Connect policy on
top: a join may only use a list that decoded completely and identifies every
mod.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping


def _unescape_rules_blob(data: bytes) -> bytes:
    """Undo DayZ's escaping: 0x01 0x01 -> 0x01, 0x01 0x02 -> 0x00, 0x01 0x03 -> 0xFF.

    Must run on the joined payload, not per chunk, so an escape pair split
    across two chunks still decodes. Any other ``0x01 xx`` becomes ``xx``; a
    lone trailing 0x01 is kept.
    """
    out, i = bytearray(), 0
    while i < len(data):
        b = data[i]
        if b == 0x01 and i + 1 < len(data):
            nxt = data[i + 1]
            out.append({0x01: 0x01, 0x02: 0x00, 0x03: 0xFF}.get(nxt, nxt))
            i += 2
        else:
            out.append(b)
            i += 1
    return bytes(out)


def parse_mod_blob(blob: bytes) -> dict[str, Any]:
    """Decode the reassembled, unescaped DayZ mod payload.

    Layout: u8 version, u8 overflow flags, u8 DLC flags, u8 reserved, one u32
    hash per set DLC flag bit, u8 mod count; per mod: u32 hash, u8 Workshop-ID
    length (low 4 bits), Workshop ID (little endian), u8 name length, name
    (UTF-8). Then u8 signature count and length-prefixed signing-key names.

    A payload that ends inside the mod list yields the complete mods read so
    far with ``mods_truncated`` set. The overflow flag is reported but does
    not mean mods are missing (UC measurement, 2026-12-02).

    Raises ValueError when the header, DLC hashes or mod count are missing.
    """
    if len(blob) < 5:
        raise ValueError("mod payload too short")
    version, overflow, dlc = blob[0], blob[1], blob[2]
    offset = 4
    dlc_hashes = []
    for _ in range(bin(dlc).count("1")):
        if offset + 4 > len(blob):
            raise ValueError("truncated DLC hashes")
        dlc_hashes.append(struct.unpack_from("<I", blob, offset)[0])
        offset += 4
    if offset >= len(blob):
        raise ValueError("missing mod count")
    count = blob[offset]
    offset += 1
    mods, truncated = [], False
    for _ in range(count):
        if offset + 5 > len(blob):
            truncated = True
            break
        mod_hash = struct.unpack_from("<I", blob, offset)[0]
        id_len = blob[offset + 4] & 0x0F
        start = offset + 5
        if start + id_len + 1 > len(blob):
            truncated = True
            break
        workshop_id = int.from_bytes(blob[start:start + id_len], "little")
        name_len = blob[start + id_len]
        name_start = start + id_len + 1
        if name_start + name_len > len(blob):
            truncated = True
            break
        mods.append({
            "workshop_id": workshop_id,
            "name": blob[name_start:name_start + name_len].decode("utf-8", errors="replace"),
            "hash": mod_hash,
        })
        offset = name_start + name_len
    signatures, signatures_truncated = [], False
    if not truncated and offset < len(blob):
        sig_count = blob[offset]
        offset += 1
        for _ in range(sig_count):
            if offset >= len(blob) or offset + 1 + blob[offset] > len(blob):
                signatures_truncated = True
                break
            length = blob[offset]
            signatures.append(blob[offset + 1:offset + 1 + length].decode("utf-8", errors="replace"))
            offset += 1 + length
    official = any(k.lower().startswith("sign1:") for k in signatures) and \
        any(k.lower().startswith("sign2:") for k in signatures)
    return {
        "mod_payload_version": version,
        "mods_overflow": overflow,
        "dlc_flags": dlc,
        "dlc_hashes": dlc_hashes,
        "mod_count_declared": count,
        "mods": mods,
        "mods_truncated": truncated,
        "signatures": signatures,
        "signatures_truncated": signatures_truncated or truncated,
        "official": official,
    }


def _is_mod_chunk_key(key: bytes) -> bool:
    return len(key) == 2 and 1 <= key[0] <= key[1]


def decode_rule_pairs(pairs: Iterable[tuple[bytes, bytes]]) -> dict[str, Any]:
    """Split raw rule pairs into text rules and the decoded mod payload.

    A key of exactly two bytes ``[index, total]`` with ``1 <= index <= total``
    is a binary mod chunk; every other key is a text rule. A later chunk with
    the same index replaces an earlier one.

    ``mod_chunks`` is the number of distinct chunks received (0 = no mod
    payload). ``mods_complete`` is False when a chunk is missing; the payload
    is then not decoded, so an empty ``mods`` does not mean "no mods".

    Raises ValueError from ``parse_mod_blob`` for an undecodable payload.
    """
    rules: dict[str, str] = {}
    chunks: dict[int, tuple[int, bytes]] = {}
    for key, value in pairs:
        key = bytes(key)
        value = bytes(value)
        if _is_mod_chunk_key(key):
            chunks[key[0]] = (key[1], value)
        else:
            rules[key.decode("utf-8", errors="replace")] = value.decode("utf-8", errors="replace")
    result: dict[str, Any] = {
        "rules": rules,
        "mods": [],
        "mods_overflow": 0,
        "mods_complete": True,
        "mod_chunks": len(chunks),
    }
    if chunks:
        total = max(t for t, _ in chunks.values())
        result["mods_complete"] = sorted(chunks) == list(range(1, total + 1))
        if result["mods_complete"]:
            blob = _unescape_rules_blob(b"".join(chunks[i][1] for i in range(1, total + 1)))
            result.update(parse_mod_blob(blob))
    return result


def parse_rules_packet(data: bytes) -> dict[str, Any]:
    """Decode a full A2S_RULES reply (including the leading FF FF FF FF)."""
    if len(data) < 7 or data[:4] != b"\xFF\xFF\xFF\xFF" or data[4] != 0x45:
        raise ValueError("unexpected A2S_RULES reply")
    count = struct.unpack_from("<H", data, 5)[0]
    offset = 7
    pairs = []
    for _ in range(count):
        key_end = data.index(b"\x00", offset)
        key = data[offset:key_end]
        value_end = data.index(b"\x00", key_end + 1)
        value = data[key_end + 1:value_end]
        offset = value_end + 1
        pairs.append((key, value))
    return decode_rule_pairs(pairs)


def decode_rules_mapping(rules: Mapping[bytes, bytes]) -> dict[str, Any]:
    """Decode the ``dict[bytes, bytes]`` returned by ``a2s.rules(..., encoding=None)``."""
    return decode_rule_pairs(rules.items())


# Steam store app IDs of DayZ DLC, which some servers list as mods: Livonia,
# Frostline, Badlands, Soundtrack (same set as Forge).
DLC_APP_IDS = frozenset({1151700, 2968040, 3816030, 2622430})
# The DayZ Workshop opened in 2018; smaller "IDs" are junk (for example 1).
MIN_WORKSHOP_ID = 1_000_000


def workshop_id(mod_id: int) -> bool:
    """Forge's filter: True when ``mod_id`` is a plausible Workshop item."""
    return mod_id >= MIN_WORKSHOP_ID and mod_id not in DLC_APP_IDS


# ---------------------------------------------------------------------------
# Direct Connect policy
# ---------------------------------------------------------------------------

VERDICT_OK = "ok"
VERDICT_DECODE_FAILED = "decode_failed"
VERDICT_NO_MOD_PAYLOAD = "no_mod_payload"
VERDICT_INCOMPLETE = "incomplete"
VERDICT_TRUNCATED = "truncated"
VERDICT_UNIDENTIFIED = "unidentified_mods"


@dataclass(frozen=True)
class DirectConnectModVerdict:
    """Whether a decoded mod list is safe to join with.

    ``mods`` holds ``(workshop_id, name)`` pairs after the Forge filter and
    de-duplication, in server order. It is empty unless ``ok`` or
    ``unidentified_mods``; for the latter it holds the mods that do have a
    Workshop ID, which a JOIN ANYWAY uses.
    """

    status: str
    mods: tuple[tuple[int, str], ...] = ()
    unidentified_names: tuple[str, ...] = ()
    detail: str = ""
    overflow_flag: int = 0
    filtered_ids: tuple[int, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return self.status == VERDICT_OK

    def mods_json(self) -> str:
        """The mod list in the server database ``mods`` column shape."""
        return json.dumps([{"name": name, "steamWorkshopId": mid} for mid, name in self.mods])


def assess_direct_connect_mods(decoded: Mapping[str, Any] | None) -> DirectConnectModVerdict:
    """Apply the Direct Connect join policy to a decoded rules result.

    Blocks when there is no mod payload, a chunk is missing or the list is
    cut off. The overflow flag never blocks. Any mod with Workshop ID 0 gives
    ``unidentified_mods``: not ``ok``, but the remaining mods are kept so the
    player can choose to join without the unidentified ones (no guessing).
    The Forge filter drops DLC app IDs and junk IDs, and duplicate IDs keep
    their first occurrence.
    """
    if not isinstance(decoded, Mapping):
        return DirectConnectModVerdict(VERDICT_DECODE_FAILED, detail="no decoded rules")
    overflow = int(decoded.get("mods_overflow") or 0)
    if int(decoded.get("mod_chunks") or 0) <= 0:
        return DirectConnectModVerdict(
            VERDICT_NO_MOD_PAYLOAD, detail="the server sent no mod list", overflow_flag=overflow,
        )
    if not decoded.get("mods_complete"):
        return DirectConnectModVerdict(
            VERDICT_INCOMPLETE, detail="part of the mod list was not received", overflow_flag=overflow,
        )
    mods = list(decoded.get("mods") or [])
    if decoded.get("mods_truncated"):
        return DirectConnectModVerdict(
            VERDICT_TRUNCATED,
            detail=f"the server's mod list is cut off ({len(mods)} of {decoded.get('mod_count_declared')})",
            overflow_flag=overflow,
        )
    unidentified = tuple(str(m.get("name") or "") for m in mods if int(m.get("workshop_id") or 0) == 0)
    kept: list[tuple[int, str]] = []
    filtered: list[int] = []
    seen: set[int] = set()
    for mod in mods:
        mid = int(mod.get("workshop_id") or 0)
        if mid == 0:
            continue
        if not workshop_id(mid):
            filtered.append(mid)
            continue
        if mid in seen:
            continue
        seen.add(mid)
        kept.append((mid, str(mod.get("name") or "")))
    if unidentified:
        return DirectConnectModVerdict(
            VERDICT_UNIDENTIFIED,
            mods=tuple(kept),
            unidentified_names=unidentified,
            detail=f"{len(unidentified)} mod(s) have no Workshop ID",
            overflow_flag=overflow,
            filtered_ids=tuple(filtered),
        )
    return DirectConnectModVerdict(
        VERDICT_OK, mods=tuple(kept), overflow_flag=overflow, filtered_ids=tuple(filtered),
    )


def assess_direct_connect_rules(rules: Mapping[bytes, bytes] | None) -> DirectConnectModVerdict:
    """Decode ``a2s.rules(..., encoding=None)`` output and apply the policy."""
    if not isinstance(rules, Mapping):
        return DirectConnectModVerdict(VERDICT_DECODE_FAILED, detail="no rules reply")
    try:
        decoded = decode_rules_mapping(rules)
    except (ValueError, TypeError) as exc:
        return DirectConnectModVerdict(VERDICT_DECODE_FAILED, detail=f"mod list could not be decoded: {exc}")
    return assess_direct_connect_mods(decoded)
