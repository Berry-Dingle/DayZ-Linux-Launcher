"""DayZ A2S_RULES mod-list decoder (ported from UC) and the Direct Connect policy."""

import base64
import struct
from pathlib import Path

import pytest

from dzll_launcher import dayz_rules
from dzll_launcher.dayz_rules import (
    DLC_APP_IDS,
    VERDICT_DECODE_FAILED,
    VERDICT_INCOMPLETE,
    VERDICT_NO_MOD_PAYLOAD,
    VERDICT_OK,
    VERDICT_TRUNCATED,
    VERDICT_UNIDENTIFIED,
    _unescape_rules_blob,
    assess_direct_connect_mods,
    assess_direct_connect_rules,
    decode_rules_mapping,
    parse_mod_blob,
    parse_rules_packet,
    workshop_id,
)
from dzll_launcher.workshop_mods import parse_mods_from_db

# Real A2S_RULES replies captured by the UC collector (without the leading
# FF FF FF FF). Embedded because tests/fixtures/ is not tracked.
FIXTURES = {
    'dlc': {
        "mods": 24,
        "dlc_flags": 2,
        "first_mod": [3665717375, 'ColdLine_server_mods'],
        "b64": (
            "RRIAAQkAAgECAgECAQHfLcwYQYUmwgR/aH7aFENvbGRMaW5lX3NlcnZlcl9tb2RzV0dysQRZ"
            "7PHjGVJhR19EaWdpdGFsQ29kZUxvY2tIb3RmaXifkTEQBAEDp1KZFURheVotRXhwYW5zaW9u"
            "LUJ1bmRsZbFHqI0EZJqOzw5CUyBIYWNrZQACCQBkQ3JhdGW3KXqHBDuLBcYPTW91bnRzICYg"
            "U2lnaHRz2NN95wTpnJWpE1VuaXZlcnNhbFN1cHByZXNzb3JtLg4ZBOWKetEKQlMgS2V5Um9v"
            "bXrU4sAEucM/zRdMYXN0IFJvYWQgUlAgSXRlbXMgUGFja3r+H2gEanbl2hRCUyBQAAMJAGF0"
            "cm9sIEhlbGljb3B0ZXIMuO/bBCCetpcORGFicyBGcmFtZXdvcmuPAQPx6wQYQnTVFEdDIE1l"
            "ZGljaW5lIEluamVjdG9ydVMaUQQEDPvLC0F1dG9DYXJGbGlwTheJNgSwTz/OEFRlbXBlcmF0"
            "dXJlWm9uZXM/6Z8QBH8rO8UABAkAFFJhR19XaGVlbF9PZl9Gb3J0dW5l9hyxTARLKw/WFVBl"
            "cmNlbnRhZ2VIdWRfRml4X1plbsgnqasEMAPTuRFSYUdfSHVudGluZ19DYWJpbpVL54AEnL68"
            "nhtNTUcgLSBNaWdodHlzIE1pbGl0YXJ5IEdlYXJk6HNTBJLBmasNUgAFCQBhR19CYXNlSXRl"
            "bXPEJLZFBIoBAyF+F0RheVotRXhwYW5zaW9uLUxpY2Vuc2VkSncXsARlve7CF0J1aWxkaW5n"
            "c19mcm9tX01paGFseWNoFdGlsARUxPtsDVZQUEFkbWluVG9vbHMBAvr3ggRRQfbTCFJhR19D"
            "b3JlIZ0l9AQEAAYJALDvXBNDb21tdW5pdHkgRnJhbWV3b3JrCFLlmASKnDa8EFJhR19CYXNl"
            "QnVpbGRpbmcTFEFrb2wuTW91bnRzQW5kU2lnaHRzCEJhbHRhem9yD0JlYXV0aWZ1bFBvdGF0"
            "bwJDSgNkYWIEZGF5eglFeHBhbnNpb24JRml4X2FkZG8ABwkAbgtHb29kQ2l0aXplbghob2xi"
            "b3JuMg5KYWNvYl9NYW5nb19WMwpsYXN0cm9hZHJwD01pZ2h0eU1vaXR6YmVydAhNaWhhbHlj"
            "aBFNdXRhbnRTcGF3blN5c3RlbQlwc3lvcGdpcmwJcmFnX3R5c29uCFNvYnJNb2RzA1ZQUJZD"
            "bwAICQBsZExpbmUgLSBhbiBpbnRlcm5hdGlvbmFsIHN1cnZpdmFsIHNlcnZlciB3aXRoIHF1"
            "ZXN0cywgY3VzdG9tIHByb2dyZXNzaW9uLCBldmVudHMsIGR1bmdlb25zLCB0cmFkZXJzLCB1"
            "bmlxdWUgbG9jYXRpb25zLCBhbmQgY3VzAAkJAHRvbSBnYW1lcGxheSBzeXN0ZW1zLgBhbGxv"
            "d2VkQnVpbGQAMABjbGllbnRQb3J0ADIzMDIAZGVkaWNhdGVkADEAaXNsYW5kAHNha2hhbABs"
            "YW5ndWFnZQA2NTU0NQBwbGF0Zm9ybQB3aW4AcmVxdWlyZWRCdWlsZAAwAHJlcXVpcmVkVmVy"
            "c2lvbgAxMzAAdGltZUxlZnQAMTUA"
        ),
    },
    'none': {
        "mods": 0,
        "dlc_flags": 0,
        "first_mod": None,
        "b64": (
            "RQoAAQEAAgECAQIBAgECAgRkYXl6BUxpdmVuJURheVogZ2FtZXNlcnZlciBob3N0ZWQgYnkg"
            "bml0cmFkby5uZXQAYWxsb3dlZEJ1aWxkADAAY2xpZW50UG9ydAAwAGRlZGljYXRlZAAxAGlz"
            "bGFuZABjaGVybmFydXNwbHVzAGxhbmd1YWdlADY1NTQ1AHBsYXRmb3JtAHdpbgByZXF1aXJl"
            "ZEJ1aWxkADAAcmVxdWlyZWRWZXJzaW9uADEzMAB0aW1lTGVmdAAxNQA="
        ),
    },
    'big': {
        "mods": 54,
        "dlc_flags": 0,
        "first_mod": [3562430100, 'TWDA Mods'],
        "b64": (
            "RSUAARwAAgECAQIBAjZRKjf8BJReVtQJVFdEQSBNb2Rzx/DcZQQudbnkJ0FkdmFuY2VkIFdl"
            "YXBvbiBTY29wZXMgKExFR0FDWSBWRVJTSU9OKStnT5YEzZAWyxJNYWhhcmxpa2FQSF9Ib3Vz"
            "ZXNQ68BNBJH5osMTTm9tTm9tIENvbGxlYwACHAB0aWJsZXOKI121BDXCoqMXTG9mdERNb2RH"
            "UiBDbG90aGVzIFBhY2t4cK0/BCbGTZMIRGF5WiBEb2fAwo59BDLWVbcJRm9YeVJhZGlvIlbi"
            "vQSU5HvbEkR5bmFtaWMgU2NhdmVuZ2luZ1ZUpcwEx7HbxAVDb29rWvudpEsEya2aAAMcAKsL"
            "UmFHX0JlZUhpdmWwqo2NBH5lHpoSQ3VzdG9tIEVtYmxlbSBUYWdzWoULxQQNenyhE0FkbWly"
            "YWxzIERpdmluZyBNb2RQawIYBOZGla0WQWRtaXJhbHMgUGFyYWNodXRlIE1vZElylNAEPSv5"
            "2hxCTFIgUG9ydGFibGUgSG8ABBwAdXNlcyBVcGdyYWRlZLxuuqkEBdBzyxBBSnMgQ3JlYXR1"
            "cmVzIFYy7ZUhrAQ0CW2zD1BhcmFnb24gU3RvcmFnZVnOG6kEigs84A9BbGNvaG9sX0JyZXdl"
            "cnl1UxpRBAQM+8sLQXV0b0NhckZsaXBZ3GjJBLaMlM4QaU03c19EcgAFHAB1Z1J1bm5pbmdB"
            "du0nBD6gU7sXSXRzQVRyZWVlIENyYWZ0aW5nIFBsdXMZdPqaBE+3iacUVG9GdSBWaXJ0dWFs"
            "IFN0b3JhZ2UXpg8OBLOcS3obUHZabW9EIEN1c3RvbWlzYWJsZSBab21iaWVzRdiH4ATgELyu"
            "FUZvcndhcmQgAAYcAE9wZXJhdG9yIEdlYXLeZJwEBEq2fd4JVFdEQSBNcnNIvC/OggRqopuv"
            "HlBhcmFnb24gR2VhciBhbmQgQXJtb3IgUmVkdWNlZJVL54AEnL68nhtNTUcgLSBNaWdodHlz"
            "IE1pbGl0YXJ5IEdlYXJt7xPdBIJGk6weTU1HIC0gSGEABxwAbGYgTWVnYSBJbnZlbnRvcnkg"
            "U2l6ZYBQRnoExBWfkQ1TTkFGVV9XZWFwb25zrRSrjAQyQ0SDEFRlZGR5c1dlYXBvblBhY2ti"
            "95+VBIYQI2QYU2VydmVyIEluZm9ybWF0aW9uIFBhbmVsxxBmvwSKXbh9F1RydWx5IFVubGlt"
            "aQAIHAB0ZWQgU3RhbWluYZLRZmkENe0pahU2SVggRGF5WiBBdXRvIFJ1biBNb2RtmW6yBNSb"
            "g6AdUmVkRmFsY29uIEZsaWdodCBTeXN0ZW0gSGVsaXoVxRqYBAmS7skVNEtCT1NTS1ZlaGlj"
            "bGVQYWNrYWdl7oOpygQ0k1DLEE1haGFyAAkcAGxpa2FQSF9DYXJzVl4BAh4EaE0hegpNdWNo"
            "Q2FyS2V51IQsBQTquFPLE01haGFybGlrYVBIX0NhcnNNQ0tk6HNTBJLBmasNUmFHX0Jhc2VJ"
            "dGVtc4eL0w4E5zKtqxBSYUdfVmVoaWNsZV9QYWNrAQL694IEUUH20whSYUdfQ28AChwAcmUP"
            "uO0tBOJw+2UQQmFzZUJ1aWxkaW5nUGx1cxqtSEcEQ5eTpgtCQlBJdGVtUGFja8CBrAcE6tQe"
            "YghDb2RlTG9jawsimKIEZ+apjg9UZXJyYWluIElzbGFuZHPREEJeBINNVV0MQnVpbGRlckl0"
            "ZW1zmqK3PQSXKKmHEkRheQALHABaIEVkaXRvciBMb2FkZXK0TCtOBLLtuc0LVFdEQSBCdW5r"
            "ZXLFu6yiBD7bfNsMVFdEQSBNYXBsaW5rbyuaqAT39fSPBUJhbm92ztpWlAQ1hnmmEURheVot"
            "RXhwYW5zaW9uLUFJnCyL1gRc3pmIE0RheVotRXhwYW5zaW9uLUNvAAwcAHJl69fUOwS7TVvN"
            "DFRXREEgVEJNbExpYgy479sEIJ62lw5EYWJzIEZyYW1ld29yayGdJfQEBLDvXBNDb21tdW5p"
            "dHkgRnJhbWV3b3JroQc0S0JPU1NLA0FETQthZmZlbmIzcnRWMglhRlVCQVJtb2QTYWdlbnQw"
            "MDEuQUlXYXIADRwAWm9uZXMVYWdlbnQwMDEuS25vY2tLbm9ja0FJGmFnZW50MDAxLktub2Nr"
            "S25vY2tab21iaWVzBEFKNDUOYXNvcnJ5Y2FuYWRpYW4FQmFub3YDQkJQCkJlbGR1bXNLZXkJ"
            "QmlnR3JhbXBhCUJsYWNrb3V0cxNCTFJfUG9ydGFibAAOHABlX0hvdXNlcwRCdUdzAQFDEkM0"
            "QmFzZVJhaWRieURtaXRyaQhDYXRhbHlzdBVjYmRhZHZhbmNlZHJhaWR0b29sczEaY2JkbG9v"
            "dHJvb21yYWlkaW5nYWRkb24xMjETY2JkbG9vdHJvb21zeXN0ZW0xMhJjYmR6b21iaWVjcmVh"
            "AA8cAHR1cmVzCUNiZF9jaGllZgtjZnRvb2xzUm9vdAJDSgpDb2RlTG9ja3YzC0N5cGVSZXZl"
            "bmdlA2RhYhREYU1hZGVzVHhfUHVibGljX0tleQlEYW5ueURvb20HRGF2ZV9WNARkYXl6EERh"
            "eVpDb21tb253ZWFsdGgURGVhZkZlbGkAEBwAY2lhUGxheXNEYXlaC0RlYW5vc0JlYW5vDmRl"
            "Y2Vhc2VkX3N0ZWFtCmRlZXJpc2xlNTkMRGV2Q2FybG9zS2V5CkRldlBlZHJvc28KRGlzYXBy"
            "b3ZhbANESVcGZG5hX2tjBERvcGULRXF1aWxpYnJpdW0FRXJtaXEJRXZnZW55XwARHABfTglF"
            "eHBhbnNpb24LRklTSF9IVU5URVIJRk1TX1YyS2V5D0ZvcnR1bmVGdWxsUGFjawRGb1h5DkZy"
            "ZWV6ZXNIaWRlb3V0B0Z1bmF0aWMHRnVua2RvYwNHZWIJR0xNZXRyaWNzD0dvb2RlbmVzc1B1"
            "YmxpYwlHb3JtaXJuVEkEABIcAEhEU04JSGVsa2hpYW5hCGhvbGJvcm4yAkhQB2hwc2tuejEH"
            "SHVudGVyeghJY2VCbGFkZQNpTEwGaW5raWhoBklua290YRRJbnZlbnRvcnlQbHVzUGx1c19W"
            "MwtJdHNBVHJlZWV2Mg5KYWNvYl9NYW5nb19WMwlKb3NlY2l0b3gAExwAGEpQSk1vZEdyb3Vw"
            "X0JQUF9XZWxsX0ZpeARMNERTCExhbWJvUzJODkxCbWFzdGVyUHViX3YzCmxpcXVpZHJvY2sF"
            "TGl2ZW4KTHVrb3dMb2NvcwttYWhhcmxpa2F2MgRNYXNzBU1CTXYzD21lcmt6b25lX3B1Ymxp"
            "Yw9NaWdodAAUHAB5TW9pdHpiZXJ0Bk1yc0hhYgtNcnNIYWJhbmVybxBNcl9OZWdhdGl2ZV9W"
            "MS4wCE11bmdoYXJkEU11dGFudFNwYXduU3lzdGVtDk1aU1NfQWRtaW5Ub29sB05hbWFudEgK"
            "TmVvbk11cmRlcghOZXh1c1owNgVOSUdIVApOaWthABUcAHBvbHNldAZOaW5qaW4GTm9tTm9t"
            "DE5vdEFCYW5hbmFWMwROb3haCU9tZWdhVGVjaARPd2VuBFBBTjEHUGFyYWdvbgdwZWV0cGFu"
            "BXBpenphBFBvcGURUHd3Tl9GbGlnaHRTeXN0ZW0EcXVhZAlyYWdfdHlzb24JUmVkRmFsY28A"
            "FhwAbgdSZXR1cm4wDFJFVl9CVE1QX0ZJWAlSRkZTSGVsaXoFUmx5ZWgKUm9va3N0YXI4MwhS"
            "VVM2N3BhaxhSdXNzaWFuVmFuaWxsYV9LdTRlci5vZmYCUloEUlpFTQ5TZXJ2ZXJQYW5lbF9W"
            "MwlTZm1wbGF5ZXIgU0hPVFN4M19VbgAXHABpdmVyc2FsXzEzMF9Db21wYXRfS0VZDnNpYm5p"
            "Y19tb2RkYXl6DlNpbmZhbGxNb2RUZXN0A1NJWApTbWlsZVdvb2R5B3NuMHdMb3cQU05BRlVf"
            "V2VhcG9uc19WMQhTb2JyTW9kcwxUQkJhc2ljTmVlZHMLVEJDYXJEZWFsZXIHABgcAFRCQ2Fy"
            "cnkNVEJEYWlseVJld2FyZA9UQkR5bmFtaWNUcmFkZXISVEJKZXdlbHNPZlN1cnZpdmFsBVRC"
            "TGliDFRCUmVhbEVzdGF0ZQ5UQlJldml2ZVBsYXllchJUQlNlY29uZEhhbmRNYXJrZXQKVEJX"
            "YXJQYXJ0eQ5UZWRkeXMAGRwAYW1tbGVyVjIOVGVyamVCcnVveWdhcmQIVGlwNFNlcnYPVHJp"
            "dW1waEFJQ29udm95DlRyaXVtcGhUZW50Rml4FVRydWx5VW5saW1pdGVkU3RhbWluYQ10c2xz"
            "ZXJ2ZXJwYWNrDHR0ZWV0dC1za2lucxFUV0RBU2VydmVyYmFjawAaHABrZXkTdHdkX2FsZXhh"
            "bmRyaWFfaGVsaQlWYWxsZXlOb3cFVmF6YVAJVkdIZWxpRml4A1ZQUAlXYXJkb2cudjMMV2lu"
            "ZHN0cmlkZVYyCVhlelB1YmxpYwNZUlAKWmVuYXJjaGlzdAl6ZmJ1YnVzaWvrVFdEQSB8IEVz"
            "dC4gMjAyABscADEgfCBQdkUsIFB2UCAmIE1vZGRlZCB8IE1hcExpbmsgQ3Jvc3MtU2VydmVy"
            "IFRyYXZlbCB8IEN1c3RvbSBUcmFkZXJzLCBNaXNzaW9ucywgRXZlbnRzLCBWZWhpY2xlcywg"
            "QmFzZSBCdWlsZGluZyAmIEV4Y2x1c2l2ZSBGZWEAHBwAdHVyZXMgfCBBY3RpdmUgQWRtaW5z"
            "ICYgRnJpZW5kbHkgQ29tbXVuaXR5IHwgQ2hlcm5hcnVzLCBMaXZvbmlhLCBCYW5vdiAmIERl"
            "ZXJJc2xlIHwgVFdEQS5JTkZPAGFsbG93ZWRCdWlsZAAwAGNsaWVudFBvcnQAMABkZWRpY2F0"
            "ZWQAMQBpc2xhbmQAY2hlcm5hcnVzcGx1cwBsYW5ndWFnZQA2NTU0NQBwbGF0Zm9ybQB3aW4A"
            "cmVxdWlyZWRCdWlsZAAwAHJlcXVpcmVkVmVyc2lvbgAxMzAAdGltZUxlZnQAMTUA"
        ),
    },
}


def reply(kind):
    return b"\xFF\xFF\xFF\xFF" + base64.b64decode(FIXTURES[kind]["b64"])


def rule_pairs(packet):
    """Split an A2S_RULES reply into raw (key, value) pairs, as a2s.rules(encoding=None) does."""
    count, offset, pairs = struct.unpack_from("<H", packet, 5)[0], 7, []
    for _ in range(count):
        key_end = packet.index(b"\x00", offset)
        value_end = packet.index(b"\x00", key_end + 1)
        pairs.append((packet[offset:key_end], packet[key_end + 1:value_end]))
        offset = value_end + 1
    return pairs


def build_reply(pairs):
    out = b"\xFF\xFF\xFF\xFF\x45" + struct.pack("<H", len(pairs))
    for key, value in pairs:
        out += key + b"\x00" + value + b"\x00"
    return out


def escape(raw):
    out = bytearray()
    for b in raw:
        if b == 0x01:
            out += b"\x01\x01"
        elif b == 0x00:
            out += b"\x01\x02"
        elif b == 0xFF:
            out += b"\x01\x03"
        else:
            out.append(b)
    return bytes(out)


def chunk_rules(escaped, size):
    pieces = [escaped[i:i + size] for i in range(0, len(escaped), size)]
    total = len(pieces)
    pairs = [(bytes([i, total]), piece) for i, piece in enumerate(pieces, start=1)]
    return pairs + [(b"island", b"chernarusplus"), (b"timeLeft", b"15")]


def mod_blob(mods, dlc=0, dlc_hashes=(), cut=None, id_len=None):
    """Same synthetic builder as UC's tests; mods are (workshop_id, name)."""
    out = bytes([2, 0, dlc, 0]) + b"".join(struct.pack("<I", h) for h in dlc_hashes) + bytes([len(mods)])
    for wid_value, name in mods:
        length = 4 if id_len is None else id_len
        wid = wid_value.to_bytes(length, "little") if length else b""
        out += struct.pack("<I", 0xABCD) + bytes([length]) + wid + bytes([len(name)]) + name.encode()
    return out[:cut] if cut else out


def drop_mod_chunk(packet, index):
    kept = [
        (k, v) for k, v in rule_pairs(packet)
        if not (len(k) == 2 and k[0] == index and 1 <= k[0] <= k[1])
    ]
    return build_reply(kept)


# --- ported UC behaviour ---------------------------------------------------


def test_real_dayz_rules_replies_decode_mods_and_text_rules():
    for kind, expected in FIXTURES.items():
        rules = parse_rules_packet(reply(kind))
        assert len(rules["mods"]) == expected["mods"]
        assert rules.get("dlc_flags", 0) == expected["dlc_flags"]
        assert rules["mods_complete"] and not rules.get("mods_truncated")
        if expected["first_mod"]:
            assert [rules["mods"][0]["workshop_id"], rules["mods"][0]["name"]] == expected["first_mod"]
        assert "island" in rules["rules"] and "timeLeft" in rules["rules"]
    dlc = parse_rules_packet(reply("dlc"))
    assert dlc["dlc_hashes"] == [3425558273]
    assert dlc["mod_chunks"] == 9 and dlc["mod_count_declared"] == 24


def test_dlc_capture_known_mods_in_order():
    ids = [m["workshop_id"] for m in parse_rules_packet(reply("dlc"))["mods"][:6]]
    assert ids == [3665717375, 3824282713, 2572331007, 3482229348, 3322252091, 2845154537]


def test_big_capture_decodes_signatures():
    big = parse_rules_packet(reply("big"))
    assert big["mod_chunks"] == 28 and len(big["mods"]) == 54
    assert big["signatures"] and big["signatures"][0] and not big["signatures_truncated"]


def test_none_capture_is_genuinely_empty():
    none = parse_rules_packet(reply("none"))
    assert none["mod_chunks"] == 1 and none["mods_complete"]
    assert none["mod_count_declared"] == 0 and none["mods"] == []
    assert none["signatures"] == ["dayz", "Liven"]


def test_mod_blob_dlc_hashes_and_server_truncation():
    full = parse_mod_blob(mod_blob([(1559212036, "CF"), (1564026768, "COT")], dlc=0b101, dlc_hashes=(1, 2)))
    assert [m["name"] for m in full["mods"]] == ["CF", "COT"] and full["dlc_hashes"] == [1, 2]
    cut = parse_mod_blob(mod_blob([(1559212036, "CF"), (1564026768, "COT")], cut=-2))
    assert [m["name"] for m in cut["mods"]] == ["CF"]
    assert cut["mods_truncated"] and cut["mod_count_declared"] == 2


def test_signature_keys_official_flag():
    blob = mod_blob([(1559212036, "CF")]) + bytes([3]) + b"\x04dayz" + b"\x08sign1:ab" + b"\x08sign2:cd"
    parsed = parse_mod_blob(blob)
    assert parsed["signatures"] == ["dayz", "sign1:ab", "sign2:cd"]
    assert parsed["official"] and not parsed["signatures_truncated"]
    cut = parse_mod_blob(blob[:-3])
    assert cut["signatures"] == ["dayz", "sign1:ab"] and cut["signatures_truncated"] and not cut["official"]


def test_missing_chunk_is_incomplete_not_empty():
    gap = parse_rules_packet(drop_mod_chunk(reply("dlc"), 3))
    assert not gap["mods_complete"] and gap["mod_chunks"] == 8 and gap["mods"] == []
    bare = parse_rules_packet(drop_mod_chunk(reply("none"), 1))
    assert bare["mods_complete"] and bare["mod_chunks"] == 0


@pytest.mark.parametrize("blob, message", [
    (b"\x02\x00\x00\x00", "too short"),
    (b"\x02\x00\x01\x00\x01\x02", "truncated DLC hashes"),
    (b"\x02\x00\x01\x00\x01\x02\x03\x04", "missing mod count"),
])
def test_undecodable_payloads_raise(blob, message):
    with pytest.raises(ValueError, match=message):
        parse_mod_blob(blob)


def test_unexpected_reply_header_raises():
    with pytest.raises(ValueError):
        parse_rules_packet(b"\xFF\xFF\xFF\xFF\x49\x00\x00")


# --- escape and chunk edge cases (no real fixture exists) ------------------


def test_unescape_map():
    assert _unescape_rules_blob(b"\x01\x01\x01\x02\x01\x03") == b"\x01\x00\xFF"
    assert _unescape_rules_blob(b"\x01\x07") == b"\x07"
    assert _unescape_rules_blob(b"ab\x01") == b"ab\x01"


def test_workshop_id_with_zero_byte_decodes():
    wid = 3_000_000_000 - (3_000_000_000 % 256)  # low byte 0x00
    assert 0 in wid.to_bytes(4, "little")
    pairs = chunk_rules(escape(mod_blob([(wid, "ZeroByte"), (2116157322, "FFByte")])), 127)
    mods = decode_rules_mapping(dict(pairs))["mods"]
    assert [m["workshop_id"] for m in mods] == [wid, 2116157322]


def test_escape_pair_split_across_chunks_decodes():
    raw = mod_blob([(1559212036, "CF"), (2116157322, "FF")])
    escaped = escape(raw)
    split_at = escaped.index(b"\x01\x03") + 1  # chunk 1 ends on the 0x01 of an escape pair
    pairs = [(b"\x01\x02", escaped[:split_at]), (b"\x02\x02", escaped[split_at:])]
    mods = decode_rules_mapping(dict(pairs))["mods"]
    assert [m["workshop_id"] for m in mods] == [1559212036, 2116157322]


def test_out_of_order_chunks_and_mapping_path_match_packet_path():
    for kind in FIXTURES:
        packet = reply(kind)
        reversed_pairs = list(reversed(rule_pairs(packet)))
        assert decode_rules_mapping(dict(reversed_pairs)) == parse_rules_packet(packet)


def test_id_length_high_bits_are_masked():
    blob = bytearray(mod_blob([(1559212036, "CF")]))
    blob[5 + 4] |= 0x30  # ID length byte of the first mod
    assert parse_mod_blob(bytes(blob))["mods"][0]["workshop_id"] == 1559212036


def test_zero_length_id_decodes_as_zero():
    parsed = parse_mod_blob(mod_blob([(0, "PrivateRepack")], id_len=0))
    assert parsed["mods"] == [{"workshop_id": 0, "name": "PrivateRepack", "hash": 0xABCD}]


# --- Forge filter ----------------------------------------------------------


def test_workshop_id_filter():
    assert workshop_id(1559212036)
    assert not workshop_id(1)
    assert not workshop_id(999_999)
    for app_id in DLC_APP_IDS:
        assert not workshop_id(app_id)


# --- Direct Connect policy -------------------------------------------------


def test_policy_accepts_real_captures():
    dlc = assess_direct_connect_mods(parse_rules_packet(reply("dlc")))
    assert dlc.status == VERDICT_OK and len(dlc.mods) == 24
    assert dlc.mods[0] == (3665717375, "ColdLine_server_mods")
    none = assess_direct_connect_mods(parse_rules_packet(reply("none")))
    assert none.status == VERDICT_OK and none.mods == ()


def test_policy_mods_json_matches_database_shape():
    verdict = assess_direct_connect_mods(parse_rules_packet(reply("big")))
    parsed = parse_mods_from_db(verdict.mods_json())
    assert [mid for mid, _ in parsed] == [mid for mid, _ in verdict.mods]
    assert parsed[0][0] == 3562430100


def test_policy_blocks_missing_chunk():
    verdict = assess_direct_connect_mods(parse_rules_packet(drop_mod_chunk(reply("dlc"), 3)))
    assert verdict.status == VERDICT_INCOMPLETE and not verdict.ok and verdict.mods == ()


def test_policy_blocks_no_mod_payload():
    verdict = assess_direct_connect_mods(parse_rules_packet(drop_mod_chunk(reply("none"), 1)))
    assert verdict.status == VERDICT_NO_MOD_PAYLOAD and not verdict.ok


def test_policy_blocks_cut_off_list():
    pairs = chunk_rules(escape(mod_blob([(1559212036, "CF"), (1564026768, "COT")], cut=-2)), 127)
    verdict = assess_direct_connect_rules(dict(pairs))
    assert verdict.status == VERDICT_TRUNCATED and verdict.mods == ()


def test_policy_flags_id_zero_names_it_and_keeps_the_rest():
    raw = mod_blob([(1559212036, "CF")]) + mod_blob([(0, "PrivateRepack")], id_len=0)[5:]
    raw = raw[:4] + bytes([2]) + raw[5:]  # mod count 2
    verdict = assess_direct_connect_rules(dict(chunk_rules(escape(raw), 127)))
    assert verdict.status == VERDICT_UNIDENTIFIED and not verdict.ok
    assert verdict.unidentified_names == ("PrivateRepack",)
    assert verdict.mods == ((1559212036, "CF"),)          # JOIN ANYWAY uses these, no guess


def test_policy_id_zero_still_filters_and_dedupes_the_rest():
    verdict = assess_direct_connect_mods({
        "mod_chunks": 1, "mods_complete": True, "mods_truncated": False,
        "mods": [{"workshop_id": 0, "name": "@A"}, {"workshop_id": 1151700, "name": "Livonia"},
                 {"workshop_id": 1559212036, "name": "CF"}, {"workshop_id": 1559212036, "name": "CF2"},
                 {"workshop_id": 0, "name": "@B"}],
    })
    assert verdict.status == VERDICT_UNIDENTIFIED and verdict.unidentified_names == ("@A", "@B")
    assert verdict.mods == ((1559212036, "CF"),) and verdict.filtered_ids == (1151700,)


def test_policy_all_mods_id_zero_leaves_no_mods():
    verdict = assess_direct_connect_mods({
        "mod_chunks": 1, "mods_complete": True, "mods_truncated": False,
        "mods": [{"workshop_id": 0, "name": "@CF"}, {"workshop_id": 0, "name": "@VPPAdminTools"}],
    })
    assert verdict.status == VERDICT_UNIDENTIFIED and verdict.mods == ()


def test_policy_filters_dlc_and_junk_ids_and_dedupes():
    raw = mod_blob([(1559212036, "CF"), (1151700, "Livonia"), (1, "junk"), (1559212036, "CF again")])
    verdict = assess_direct_connect_rules(dict(chunk_rules(escape(raw), 127)))
    assert verdict.status == VERDICT_OK
    assert verdict.mods == ((1559212036, "CF"),)
    assert verdict.filtered_ids == (1151700, 1)


def test_policy_overflow_flag_never_blocks():
    raw = bytearray(mod_blob([(1559212036, "CF")]))
    raw[1] = 8
    verdict = assess_direct_connect_rules(dict(chunk_rules(escape(bytes(raw)), 127)))
    assert verdict.status == VERDICT_OK and verdict.overflow_flag == 8


def test_policy_decode_failure():
    pairs = [(b"\x01\x01", b"\x02\x00")]  # 2-byte payload
    verdict = assess_direct_connect_rules(dict(pairs))
    assert verdict.status == VERDICT_DECODE_FAILED and not verdict.ok
    assert assess_direct_connect_rules(None).status == VERDICT_DECODE_FAILED
    assert assess_direct_connect_mods(None).status == VERDICT_DECODE_FAILED


def test_module_is_pure_no_network_or_gtk_imports():
    import ast

    tree = ast.parse(Path(dayz_rules.__file__).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= {"__future__", "json", "struct", "dataclasses", "typing"}
