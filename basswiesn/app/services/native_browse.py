"""Manual STORED_MUSIC queries. Never trust a client-supplied ContentItem.

Re-read the branch for each click so that a changed library, folder, room or
account invalidates the path. Only sanitized captions and fingerprints leave
the server. No library data is stored in the database.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hmac
import json
import re
import secrets
from typing import Literal
import unicodedata
from xml.etree import ElementTree as ET

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
from sqlalchemy.orm import Session

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import Device
from basswiesn.app.services.device_settings_writer import ClientFactory, IdentityMismatch, verify_settings_identity
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.native_media import CatalogItem, CatalogPage, catalog_entries
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.radio_notifications import bound_xml

PAGE = 20
SOURCE = "STORED_MUSIC"
ALBUM_PAGES = 5
_HANDLE_KEY = secrets.token_bytes(32)
_TERM = r"^[^\x00-\x1f\ufffe\uffff]*$"
_LOCATION = re.compile(r"(?:[a-zA-Z0-9_. $-]{1,180}|[0-9]{1,10}:[a-zA-Z0-9_. $:-]{1,160})")


def _handle(*parts: str) -> str:
    # Account names may be easy to guess. A process-local MAC prevents an
    # offline dictionary lookup, and a restart simply requires a fresh root.
    return hmac.digest(_HANDLE_KEY, json.dumps(parts).encode(), "sha256").hex()


class BrowseError(Exception):
    pass


class Crumb(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    start: int = Field(ge=1, le=2**31 - 1)
    key: str = Field(pattern=r"^[a-f0-9]{64}$")
    album_query: str = Field(default="", max_length=80, pattern=_TERM)


class BrowseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirm: bool
    library_key: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    path: list[Crumb] = Field(default_factory=list, max_length=4)
    start: int = Field(default=1, ge=1, le=2**31 - 1)
    filter: Literal["artist", "album", "track"] | None = None
    query: str = Field(default="", max_length=80, pattern=_TERM)
    resolve_album: bool = False


class LiveItem(CatalogItem):
    folder_key: str | None = None


class AlbumPreview(BaseModel):
    play_all_reported: bool
    track_count: int
    local_block: Literal["incomplete", "restricted", "ambiguous"] | None
    native_playback_available: bool = False


@dataclass(frozen=True, repr=False)
class AlbumSelection:
    """Private, rebuilt in the same transaction. Never accept a raw token from the browser."""

    account: str
    location: str
    name: str
    titles: tuple[str, ...]


class LivePage(BaseModel):
    kind: Literal["libraries", "navigate", "search", "album"]
    total: int
    items: list[LiveItem]
    next_start: int | None
    search_supported: bool
    library_keys: list[str]
    library_key: str | None
    album: AlbumPreview | None = None
    album_key: str | None = None
    _selection: AlbumSelection | None = PrivateAttr(default=None)


def _libraries(node: ET.Element, identity: str) -> dict[str, str]:
    rows = [e for e in node if e.tag in ("sourceItem", "source") and e.get("source") == SOURCE]
    if len(rows) > 32:
        raise BrowseError("LIBRARY_UNAVAILABLE")
    seen: set[str] = set()
    accounts = []
    for row in rows:
        account = row.get("sourceAccount", "")
        if account and account.casefold() in seen:
            raise BrowseError("LIBRARY_UNAVAILABLE")
        seen.add(account.casefold())
        if row.get("status") == "READY":
            if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,120}/[0-9]{1,8}", account):
                raise BrowseError("LIBRARY_UNAVAILABLE")
            accounts.append(account)
    if not accounts:
        raise BrowseError("LIBRARY_UNAVAILABLE")
    return {_handle("library", identity, account): account for account in sorted(accounts)}


def _folder(item: ET.Element, account: str, parent: str, device_id: str,
            album_query: str) -> tuple[str, ET.Element] | None:
    contents = item.findall("ContentItem")
    kind = item.findtext("type")
    if (kind not in ("dir", "album") or (album_query and kind != "album")
            or len(contents) != 1 or item.findtext("availability") not in (None, "OK")):
        return None
    entry = contents[0]
    name = item.findtext("name", "")
    location = entry.get("location", "")
    if (entry.get("source") != SOURCE or entry.get("sourceAccount") != account
            or not _LOCATION.fullmatch(location) or location != location.strip()
            or location in (".", "..") or len(name) > 160 or not name.strip()):
        return None
    key = _handle("folder", device_id, account, parent, kind, album_query, location, name)
    # Whitelist the navigation fields. Do not copy media links or opaque XML.
    result = ET.Element("item")
    if item.get("Playable") in ("0", "1"):
        result.set("Playable", item.attrib["Playable"])
    ET.SubElement(result, "name").text = name
    ET.SubElement(result, "type").text = kind
    content = ET.SubElement(result, "ContentItem", source=SOURCE, sourceAccount=account, location=location)
    if entry.get("isPresetable") in ("true", "false"):
        content.set("isPresetable", entry.attrib["isPresetable"])
    return key, result


async def _album(
    read: Callable[[int], Awaitable[tuple[CatalogPage, list[ET.Element]]]], account: str,
    library_key: str, keys: list[str], folder: ET.Element, parent: str, selectable: bool,
) -> LivePage:
    """Resolve the bounded catalog in radio order. A playall item is not a command."""
    items: list[LiveItem] = []
    tracks_in_order: list[str] = []
    location = folder.find("ContentItem")
    assert location is not None
    directory = location.attrib["location"]
    # A bare DLNA object ID or a playall marker isn't an authority to start
    # playback. Keep only explicit playable entries in one radio container.
    selectable = selectable and folder.get("Playable") == "1"
    total = -1
    for _ in range(ALBUM_PAGES):
        page, nodes = await read(len(items) + 1)
        if total != -1 and total != page.total:
            raise BrowseError("FOLDER_CHANGED")
        total = page.total
        for node, entry in zip(nodes, page.items, strict=True):
            references = node.findall("ContentItem")
            if len(references) > 1 or any(
                ref.get("source", SOURCE) != SOURCE or ref.get("sourceAccount", account) != account
                for ref in references
            ):
                raise ValueError("foreign album entry")
            if entry.kind == "track":
                ref = references[0] if references else ET.Element("missing")
                token = ref.get("location", "")
                parents = node.findall("mediaItemContainer")
                selectable = (selectable and node.get("Playable") == "1" and ref.get("source") == SOURCE
                              and ref.get("sourceAccount") == account and bool(_LOCATION.fullmatch(token))
                              and token.endswith(" TRACK") and token not in tracks_in_order
                              and len(parents) == 1 and len(parents[0].findall("ContentItem")) == 1
                              and parents[0][0].tag == "ContentItem"
                              and parents[0][0].get("source") == SOURCE
                              and parents[0][0].get("sourceAccount") == account
                              and parents[0][0].get("location") == directory
                              and parents[0].get("offset") == str(len(tracks_in_order))
                              and node.findtext("name") == entry.name)
                tracks_in_order.append(token)
            items.append(LiveItem(**entry.model_dump()))
        if total == len(items) or total > ALBUM_PAGES * PAGE:
            break
    tracks = [item for item in items if item.kind == "track"]
    markers = sum(item.kind == "playall" for item in items)
    titles = {unicodedata.normalize("NFC", item.name).strip().casefold() for item in tracks}
    block: Literal["incomplete", "restricted", "ambiguous"] | None = None
    if total != len(items):
        block = "incomplete"
    elif any(item.availability not in ("OK", "UNKNOWN") for item in items):
        block = "restricted"
    elif (not tracks or markers > 1 or markers + len(tracks) != total
          or len(titles) != len(tracks) or titles.intersection({"", "[…]"})):
        block = "ambiguous"
    result = LivePage(kind="album", total=total, items=items, next_start=None,
                      library_key=library_key, library_keys=keys, search_supported=False,
                      album=AlbumPreview(play_all_reported=markers > 0, track_count=len(tracks), local_block=block,
                                         native_playback_available=selectable and not block))
    if selectable and not block:
        ordered = tuple(entry.name for entry in tracks)
        result.album_key = _handle("album", library_key, parent, *tracks_in_order, *ordered)
        result._selection = AlbumSelection(account, directory, folder.findtext("name", ""), ordered)
    return result


async def browse(
    db: Session, device: Device, request: BrowseRequest, *,
    factory: ClientFactory, guard: Callable[[Session, Device], None],
) -> LivePage:
    query = request.query.strip()
    album_query = request.path[-1].album_query if request.path else ""
    if (not request.confirm or bool(request.filter) != bool(query)
            or request.resolve_album and (not request.path or query or request.start != 1)
            or any(step.album_query for step in request.path[:-1])
            or (album_query and (len(request.path) < 2 or query or request.start != 1
                                or album_query != album_query.strip()))
            or (query and not request.path) or (not query and request.query)):
        raise BrowseError("INVALID_BROWSE_REQUEST")
    saved = device_fingerprint(device)
    identity, address = saved[:2]
    async with device_transaction([identity]):
        def verify() -> None:
            db.refresh(device)
            if saved != device_fingerprint(device):
                raise IdentityMismatch("identity changed")
            require_unprotected_device(device, action="native_browse", requester="manual")
            guard(db, device)

        verify()
        client = factory(address, device_id=identity, request_purpose="native_browse", trigger="manual")

        async def identify() -> None:
            verify()
            xml = await client.get_xml("/info")
            bound_xml(xml, identity, "info")
            verify_settings_identity(device, xml)
            verify()

        await identify()
        support = bound_xml(await client.get_xml("/supportedURLs"), identity, "supportedURLs")
        urls = [e.get("location") for e in support.findall("URL")]
        search_ok = urls.count("/search") == 1
        if urls.count("/navigate") != 1 or ((query or album_query) and not search_ok):
            raise BrowseError("BROWSE_UNSUPPORTED")

        async def libraries() -> dict[str, str]:
            verify()
            return _libraries(bound_xml(await client.get_xml("/sources"), identity, "sources"), identity)

        accounts = await libraries()
        selected = request.library_key
        if selected is None:
            if len(accounts) > 1:
                if request.path or request.start != 1:
                    raise BrowseError("LIBRARY_CHANGED")
                await identify()
                return LivePage(kind="libraries", total=0, items=[], next_start=None, search_supported=False,
                                library_keys=list(accounts), library_key=None)
            selected = next(iter(accounts))
        if selected not in accounts:
            raise BrowseError("LIBRARY_CHANGED")
        account = accounts[selected]
        private_labels = re.compile("|".join(map(re.escape, accounts.values())), re.IGNORECASE)

        async def read_page(
            start: int, folder: ET.Element | None, term: str = "", field: str | None = None,
        ) -> tuple[CatalogPage, list[ET.Element]]:
            action = "search" if term else "navigate"
            body = ET.Element(action, source=SOURCE, sourceAccount=account)
            ET.SubElement(body, "startItem").text = str(start)
            ET.SubElement(body, "numItems").text = str(PAGE)
            if term and field:
                ET.SubElement(body, "searchTerm", filter=field).text = term
            if folder is not None:
                body.append(folder)
            await identify()
            # POST is the firmware's catalog query method; there is no /select
            # or free-form path, no transport retry and no URL dereference here.
            raw = await client.post_xml("/" + action, ET.tostring(body, encoding="unicode"))
            if len(raw.encode()) > 65536:
                raise ValueError("catalog too large")
            root = parse_xml(raw)
            if root.get("deviceID", identity).upper() != identity.upper():
                raise IdentityMismatch("catalog from another radio")
            if (root.get("source") != SOURCE or root.get("sourceAccount") != account
                    or root.tag not in (action+"Response", action+"response")):
                raise ValueError("wrong catalog")
            page, nodes = catalog_entries(root)
            if len(nodes) > PAGE or start - 1 + len(nodes) > page.total:
                raise ValueError("invalid catalog page")
            # A server may echo its account in the folder name or other
            # display fields. Inspect the raw labels before truncation; leave
            # the original navigation item local to this transaction.
            for entry, node in zip(page.items, nodes, strict=True):
                if private_labels.search(node.findtext("name", "")):
                    entry.name = "[…]"
                if private_labels.search(node.findtext("artistName", "")):
                    entry.artist = ""
                if private_labels.search(node.findtext("albumName", "")):
                    entry.album = ""
            # A previously unique account can disappear or be replaced while
            # the radio is consulting its server. Never silently pick another.
            if await libraries() != accounts:
                raise BrowseError("LIBRARY_CHANGED")
            return page, nodes

        parent = ""
        folder: ET.Element | None = None
        for index, crumb in enumerate(request.path):
            _, nodes = await read_page(crumb.start, folder, crumb.album_query, "album")
            options = [candidate for node in nodes
                       if (candidate := _folder(node, account, parent, identity, crumb.album_query))
                       and candidate[0] == crumb.key]
            if len(options) != 1:
                raise BrowseError("FOLDER_CHANGED")
            parent, folder = options[0]
            if folder.findtext("type") == "album" or request.resolve_album and index + 1 == len(request.path):
                if index + 1 != len(request.path) or query or request.start != 1:
                    raise BrowseError("INVALID_BROWSE_REQUEST")
                async def album_page(start: int, item: ET.Element = folder) -> tuple[CatalogPage, list[ET.Element]]:
                    return await read_page(start, item)

                selectable = all(urls.count(route) == 1 for route in ("/select", "/key"))
                album = await _album(album_page, account, selected, list(accounts), folder, parent, selectable)
                await identify()
                return album

        page, nodes = await read_page(request.start, folder, query, request.filter)
        await identify()
        children = [_folder(node, account, parent, identity, query) for node in nodes]
        keys = [child[0] for child in children if child]
        items = []
        for entry, child in zip(page.items, children, strict=True):
            key = (child[0] if child and keys.count(child[0]) == 1 and len(request.path) < 4
                   and request.filter in (None, "album") else None)
            items.append(LiveItem(**entry.model_dump(), folder_key=key))
        following = request.start + len(nodes)
        return LivePage(kind=page.kind, items=items, total=page.total, search_supported=search_ok,
                        library_keys=list(accounts), library_key=selected,
                        next_start=following if nodes and following <= page.total else None)
