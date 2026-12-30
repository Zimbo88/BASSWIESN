"""Data-only OLED candidates for the reviewed 27.0.6 SCM radio images.

The mapping is also the entire path allowlist. No app, loader, web resource,
update/recovery graphic or manufacturer logo is an input or destination.
Original catalogues and the resulting files must stay private.
"""
from __future__ import annotations

from hashlib import sha256
from types import MappingProxyType
from collections.abc import Mapping

from .display_prompts import labels

ORIGINALS = MappingProxyType({
    "Download-Screen-Chinese.png": "8203064011aee46fa0f2e9a628763cd67fc32424b76dc25db35ce657972a21fa",
    "Download-Screen-Dutch.png": "1ccaa062c310d0ad061c8dfb614471917fd8cdff3a2c677b481ff5fcd5870b67",
    "Download-Screen-English.png": "3bee98fd08c653e95fbea280236623edaff173fa8f5cfeaa966fb03d0eeb01a1",
    "Download-Screen-French.png": "6e45244ec535d44020d314517c126c1b5b0888913c0ac12d0f65a5bb69b47e4c",
    "Download-Screen-German.png": "b5a7487cf1a0dbbc34cff8b1342fb37d9f1968cdd2c18c228e81ee57a887878d",
    "Download-Screen-Italian.png": "af827dbee4eb532c4d099493e0fb6a00ccd03745de761257fcf1e99b64b695f5",
    "Download-Screen-Japanese.png": "e46b9514003aab5c29e4eb5532d905756176ee0a932b668e138784c737eed47f",
    "Download-Screen-Spanish.png": "4713f297eea84822e68cc3e79f41ed90b7e21968b93f0745faa965ae95b226fd",
    "CzechStrings.txt": "be9e4737b3a6d08a31e802fa762b5c1ffa987c24c8d67976856626c8da5fa3a0",
    "DanishStrings.txt": "15b6aaf7e05d8e7d86cae483badfa9b35785067614ec8d2667b843d954b660e2",
    "DutchStrings.txt": "1922ec74d449c7844c00112c9a94cb34bf1a0f02c731a0588676887cee48fd69",
    "EnglishStrings.txt": "85f38fbc24ea828fad4c05b377281f094e9d8c323c6a59b78d8fa574a3744aa3",
    "FinnishStrings.txt": "1f5cd7c383f50b61097667d0aab23c80546188a9ee0b2f136dc878dd21dcf49a",
    "FrenchStrings.txt": "01ea3ee8be6cda1eb536cb81404c1709be6fcd9bf1dd8d1c746b137a806f53fd",
    "GermanStrings.txt": "bc507c8b023c996c482212e086f5ad6db3faad9f5ce9c2443fef9d698964749c",
    "GreekStrings.txt": "e4f8d5502d089ba70e5a18a33392a5eb89980209484fae597ab30c1cb92bf4a1",
    "HungarianStrings.txt": "ec0b8bd452fe95eba6416cf768dfcd302e4bf9e1dbd11c762d25afbbdde63398",
    "ItalianStrings.txt": "d1d17b00741362dbf937954540a8306200d33828d3d248fef05cb0685f9a6be0",
    "JapaneseStrings.txt": "f3f9f7f1a0759d189636f6ff08eadf2474f95b8131097454d09db84c3ff36e4a",
    "KoreanStrings.txt": "3c7f22f5e08772dc1f8d947bb26bef45a123c44a3dda1c28f378b5e9dd8c5b8e",
    "NorwegianStrings.txt": "2652c4ed785940a32220204a738544f50bee3b80daaf5944094f9358c73cffc6",
    "PolishStrings.txt": "25f7f8636136d8b0cb73b2e23ae0c4b66e73c55d8a6fce0b657e454e4f77db01",
    "PortugueseStrings.txt": "e275b7456e751d4d2f72793ab539114066c18543f5a5eadac28e46a57e8b59ef",
    "RomanianStrings.txt": "bee70e17808ec0ef668b7cf05b218924ee894ebcd77cc1af7cefb63d17c44291",
    "RussianStrings.txt": "37a8ccde4df053f5dd16ebbd3990333042f4d23cc28d554abeb77771bd606bf4",
    "SimpChineseStrings.txt": "4f79e97322a08ce2fa8fe90215f972a9c459bfc705a080a18e672a9f1b767b8b",
    "SlovenianStrings.txt": "fe88243dc088819b5e9601a32cea347ad9dc09189b7e5551b54184acd736d18e",
    "SpanishStrings.txt": "14bbff9e8876972876b6dd46faefc04aadb29ec003a41aa59169823e67de65f6",
    "SwedishStrings.txt": "c3829ab239be0ef50171fcce5e0d75fb0984dba60f9445e785fbdcb841707a39",
    "ThaiStrings.txt": "dacc3d75000afcd1f48219f4aa829d6195c8865030991fac320df6617e255ff0",
    "TradChineseStrings.txt": "bbc5202e61e910dc34613d27480628e6d62a9a07a5d45afec3c26890f38f57b4",
    "TurkishStrings.txt": "6bffd8c1b464e4f6c4f837c14ade1c8d23be2eddff173a1c32e64b6a572e2f15",
})

PROMPTS = frozenset({1, 2, 11, 29, 30, 42, 69, 96, 97, 109, 110, 129, 131, 132, 138})


def _records(raw: bytes) -> dict[int, bytes]:
    records: dict[int, bytes] = {}
    if not raw.endswith(b"\0"):
        raise ValueError("OLED_CATALOGUE_TERMINATOR")
    for entry in raw[:-1].split(b"\0"):
        num, space, text = entry.partition(b" ")
        if not space or not num.isdigit() or len(num) > 4 or str(int(num)).encode() != num or int(num) in records:
            raise ValueError("OLED_CATALOGUE_FORMAT")
        text.decode("utf-8")
        records[int(num)] = text
    if len(records) != 156 or not PROMPTS.issubset(records):
        raise ValueError("OLED_CATALOGUE_IDS")
    return records


def _catalogue(raw: bytes, words: Mapping[int, str]) -> bytes:
    if set(words) != PROMPTS:
        raise ValueError("OLED_PROMPT_SCOPE")
    original = _records(raw)
    edited = original.copy()
    for key, text in words.items():
        value = text.encode("utf-8")
        if (not text.strip() or not text.isprintable() or "%" in text or b"%" in original[key]
                or "soundtouch" in text.casefold() or len(value) > len(original[key])):
            raise ValueError(f"OLED_PROMPT_UNSAFE:{key}")
        edited[key] = value
    result = b"".join(str(key).encode() + b" " + value + b"\0" for key, value in edited.items())
    verified = _records(result)
    if list(verified.items()) != list(edited.items()) or any(
        verified[k] != original[k] for k in original if k not in PROMPTS
    ):
        raise ValueError("OLED_CATALOGUE_DIVERGED")
    return result


def candidates(stock: Mapping[str, bytes], setup_screen: bytes) -> dict[str, bytes]:
    """Build the complete overlay or nothing; no radio or filesystem I/O."""
    # Pin the authored 128x100 indexed renderer output; arbitrary caller
    # images must not be sent to a firmware image decoder.
    if sha256(setup_screen).hexdigest() != "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b":
        raise ValueError("OLED_SETUP_SCREEN_UNKNOWN")
    if set(stock) != set(ORIGINALS):
        raise ValueError("OLED_FILE_SCOPE")
    originals = dict(stock)
    for name, expected in ORIGINALS.items():
        if sha256(originals[name]).hexdigest() != expected:
            raise ValueError(f"OLED_UNREVIEWED_RESOURCE:{name}")
    return {
        name: setup_screen if name.endswith(".png") else _catalogue(originals[name], labels(name))
        for name in ORIGINALS
    }
