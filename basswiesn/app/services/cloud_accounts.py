"""Account XML emitted by the Marge compatibility routes."""

import ipaddress
import xml.etree.ElementTree as ET
from html import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.core.protocol_identity import account_from_info
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import Device
from basswiesn.app.services.cloud_presets import content_presets_fragment, embedded_presets_xml
from basswiesn.app.services.provider_registry import provider_rows
from basswiesn.app.services.xml import sources_xml

_TIMESTAMP = "2026-06-20T00:00:00.000+00:00"


def sourceproviders_xml() -> str:
    rows = "".join(
        f'<sourceprovider id="{service["provider_id"]}"><createdOn>{_TIMESTAMP}</createdOn>'
        f'<name>{service["name"]}</name><updatedOn>{_TIMESTAMP}</updatedOn></sourceprovider>'
        for service in provider_rows()
    )
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><sourceProviders>{rows}</sourceProviders>'


def account_source_rows_xml() -> str:
    rows = []
    for service in provider_rows():
        if not service.get("source_visible"):
            continue
        name = service["name"]
        label = name.replace("_", " ").title()
        rows.append(
            f'<source id="{service["source_id"]}" type="Audio" displayName="">'
            f"<createdOn>{_TIMESTAMP}</createdOn>"
            f'<credential type="token">{escape(service.get("credential", ""))}</credential>'
            f"<name>{name}</name>"
            f'<sourceproviderid>{service["provider_id"]}</sourceproviderid>'
            f"<sourcename>{escape(label)}</sourcename>"
            "<sourceSettings/>"
            f"<updatedOn>{_TIMESTAMP}</updatedOn>"
            "<username></username>"
            "</source>"
        )
    return "".join(rows)


def _belongs_to_account(device: Device, account_id: str) -> bool:
    if account_id and account_from_info(device.info_xml or "") != account_id:
        return False
    try:
        address = ipaddress.ip_address(device.ip_address)
    except ValueError:
        return False
    return address.version == 4 and not address.is_loopback and not address.is_link_local


def account_devices_xml(db: Session, account_id: str = "", *, device_id: str | None = None) -> str:
    # Filter first. The batched preset read must not cross account boundaries.
    query = select(Device).order_by(Device.name)
    if device_id is not None:
        query = query.where(Device.device_id == device_id)
    devices = [
        device for device in db.scalars(query)
        if _belongs_to_account(device, account_id)
    ]
    presets = embedded_presets_xml(db, [device.device_id for device in devices])
    rows = []
    for device in devices:
        rows.append(
            f'<device deviceid="{escape(device.device_id, quote=True)}">'
            f'<attachedProduct product_code="{escape(device.model or "SoundTouch", quote=True)}">'
            "<components/>"
            f"<productlabel>{escape(device.model or 'SoundTouch')}</productlabel>"
            f"<serialnumber>{escape(device.device_id)}</serialnumber>"
            "<updatedOn>2026-06-19T00:00:00.000+00:00</updatedOn>"
            "</attachedProduct>"
            "<createdOn>2026-06-19T00:00:00.000+00:00</createdOn>"
            f"<firmwareVersion>{escape(device.firmware or '')}</firmwareVersion>"
            f"<ipaddress>{escape(device.ip_address)}</ipaddress>"
            f"<name>{escape(device.name)}</name>"
            f"<presets>{presets[device.device_id]}</presets>"
            "<recents/>"
            "<updatedOn>2026-06-19T00:00:00.000+00:00</updatedOn>"
            "</device>"
        )
    return "".join(rows)


def account_device_xml(db: Session, account_id: str, device_id: str) -> str:
    # A missing registration still needs a single, minimal device response,
    # not another member of the household or an empty account collection.
    return account_devices_xml(db, account_id, device_id=device_id) or (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<device deviceid="{escape(device_id, quote=True)}">'
        f"<createdOn>{_TIMESTAMP}</createdOn><updatedOn>{_TIMESTAMP}</updatedOn></device>"
    )


def account_full_xml(account_id: str, db: Session) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<account id="{escape(account_id, quote=True)}">'
        "<accountStatus>OK</accountStatus>"
        f"<devices>{account_devices_xml(db, account_id)}</devices>"
        "<mode>global</mode>"
        "<preferredLanguage>en</preferredLanguage>"
        "<providerSettings/>"
        f"<sources>{account_source_rows_xml()}</sources>"
        "</account>"
    )


def marge_full_xml(db: Session, device_id: str) -> str:
    # Only the outer document carries a prolog. Keep standalone sources
    # unchanged and embed the same ContentItem projection as /presets.
    sources = ET.tostring(parse_xml(sources_xml()), encoding="unicode")
    return (
        '<?xml version="1.0" encoding="UTF-8"?><boseAccount>'
        f"{sources}{content_presets_fragment(db, device_id)}<recents /></boseAccount>"
    )


def marge_recents_xml() -> str:
    """Return an empty but schema-valid Marge recents collection."""
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><recents/>'


def provider_settings_xml(account_id: str) -> str:
    # Same empty collection as /full. The local station catalog has neither
    # an Amazon streaming-quality contract nor Spotify trial information.
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><providerSettings/>'
