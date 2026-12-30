"""Curated defaults only. Keep the two startup catalogs consistent in one transaction."""
from __future__ import annotations

import json
from typing import NamedTuple

from sqlalchemy import Connection, Engine, func, or_
from sqlalchemy.dialects.sqlite import insert

from basswiesn.app.db.database import Base


class ModelProfile(NamedTuple):
    key: str
    product: str
    family: str
    device_class: str
    polling: str
    aliases: list[str]
    capabilities: dict[str, bool | None]
    limitations: str


def _model_defaults() -> list[dict[str, object]]:
    models = [
        ModelProfile("soundtouch_portable", "SoundTouch Portable", "SoundTouch Portable", "portable", "idle_online", ["soundtouch portable", "portable", "taigan"], {
            "battery_supported": False, "display_supported": True, "wifi_supported": True, "preset_buttons_supported": True,
            "preset_write_supported": True, "multiroom_supported": True, "power_key_supported": True,
            "standby_wakeup_supported": True, "source_query_supported": True, "service_availability_supported": True,
            "now_playing_supported": True, "volume_supported": True, "zone_supported": True,
            "safe_auto_power": True, "safe_auto_preset_recovery": True, "safe_background_polling": True,
            "telnet_reboot_supported": None, "standby_clock_recovery_supported": None,
            "battery_feature_removed": True,
        }, "Portable models are recognized, but BASSWIESN 1.5.0 no longer applies Portable-only polling, power or battery restrictions."),
        ModelProfile("soundtouch_10", "SoundTouch 10", "SoundTouch 10", "stationary", "idle_online", ["soundtouch 10", "st10", "rhino"], {
            "battery_supported": False, "display_supported": False, "wifi_supported": True, "aux_supported": True, "bluetooth_supported": True,
            "preset_buttons_supported": True, "preset_write_supported": True, "multiroom_supported": True,
            "power_key_supported": True, "standby_wakeup_supported": True, "source_query_supported": True,
            "service_availability_supported": True, "now_playing_supported": True, "volume_supported": True, "zone_supported": True,
            "safe_auto_power": True, "safe_auto_preset_recovery": True, "safe_background_polling": True,
        }, ""),
        ModelProfile("soundtouch_20", "SoundTouch 20", "SoundTouch 20", "stationary", "idle_online", ["soundtouch 20", "st20", "spotty"], {
            "battery_supported": False, "display_supported": True, "wifi_supported": True, "ethernet_supported": True,
            "preset_buttons_supported": True, "preset_write_supported": True, "multiroom_supported": True,
            "power_key_supported": True, "standby_wakeup_supported": True, "source_query_supported": True,
            "service_availability_supported": True, "now_playing_supported": True, "volume_supported": True, "zone_supported": True,
            "safe_auto_power": True, "safe_auto_preset_recovery": True, "safe_background_polling": True,
        }, ""),
        ModelProfile("soundtouch_30", "SoundTouch 30", "SoundTouch 30", "stationary", "idle_online", ["soundtouch 30", "st30", "mojo"], {
            "battery_supported": False, "display_supported": True, "wifi_supported": True, "ethernet_supported": True,
            "preset_buttons_supported": True, "preset_write_supported": True, "multiroom_supported": True,
            "power_key_supported": True, "standby_wakeup_supported": True, "source_query_supported": True,
            "service_availability_supported": True, "now_playing_supported": True, "volume_supported": True, "zone_supported": True,
            "safe_auto_power": True, "safe_auto_preset_recovery": True, "safe_background_polling": True,
        }, ""),
        ModelProfile("soundtouch_300", "SoundTouch 300", "SoundTouch 300", "stationary", "idle_online", ["soundtouch 300", "st300", "ginger"], {
            "battery_supported": False, "wifi_supported": True, "ethernet_supported": True, "hdmi_supported": True,
            "preset_buttons_supported": True, "preset_write_supported": True, "multiroom_supported": True,
            "power_key_supported": True, "standby_wakeup_supported": True, "source_query_supported": True,
            "service_availability_supported": True, "now_playing_supported": True, "volume_supported": True, "zone_supported": True,
            "safe_auto_power": True, "safe_auto_preset_recovery": True, "safe_background_polling": True,
        }, "Soundbar features vary by firmware; expose writes only after read-back."),
        ModelProfile("wave_soundtouch", "Wave SoundTouch", "Wave SoundTouch", "stationary", "idle_online", ["wave soundtouch", "wave"], {
            "battery_supported": False, "display_supported": True, "wifi_supported": True, "preset_buttons_supported": True,
            "preset_write_supported": True, "multiroom_supported": True, "power_key_supported": True,
            "standby_wakeup_supported": True, "source_query_supported": True, "service_availability_supported": True,
            "now_playing_supported": True, "volume_supported": True, "zone_supported": True, "safe_auto_power": True,
            "safe_auto_preset_recovery": True, "safe_background_polling": True,
            "telnet_reboot_supported": None, "standby_clock_recovery_supported": True, "battery_feature_removed": True,
        }, ""),
        ModelProfile("wireless_link", "SoundTouch Wireless Link", "SoundTouch Wireless Link", "stationary", "idle_online", ["wireless link", "soundtouch wireless link"], {
            "battery_supported": False, "display_supported": False, "wifi_supported": True, "ethernet_supported": True,
            "aux_supported": True, "bluetooth_supported": True, "preset_buttons_supported": True, "preset_write_supported": True,
            "multiroom_supported": True, "power_key_supported": True, "standby_wakeup_supported": True,
            "source_query_supported": True, "service_availability_supported": True, "now_playing_supported": True,
            "volume_supported": True, "zone_supported": True, "safe_auto_power": True, "safe_auto_preset_recovery": True,
            "safe_background_polling": True,
        }, ""),
        ModelProfile("sa4", "SA-4", "SA-4", "stationary", "idle_online", ["sa-4", "sa4"], {
            "battery_supported": False, "wifi_supported": True, "preset_buttons_supported": True, "preset_write_supported": True,
            "multiroom_supported": True, "power_key_supported": True, "standby_wakeup_supported": True,
            "source_query_supported": True, "service_availability_supported": True, "now_playing_supported": True,
            "volume_supported": True, "zone_supported": True, "safe_auto_power": True, "safe_auto_preset_recovery": True,
            "safe_background_polling": True,
        }, ""),
        ModelProfile("sa5", "SA-5", "SA-5", "stationary", "idle_online", ["sa-5", "sa5"], {
            "battery_supported": False, "wifi_supported": True, "ethernet_supported": True, "preset_buttons_supported": True,
            "preset_write_supported": True, "multiroom_supported": True, "power_key_supported": True, "standby_wakeup_supported": True,
            "source_query_supported": True, "service_availability_supported": True, "now_playing_supported": True,
            "volume_supported": True, "zone_supported": True, "safe_auto_power": True, "safe_auto_preset_recovery": True,
            "safe_background_polling": True,
        }, ""),
        ModelProfile("lifestyle_soundtouch", "Lifestyle mit SoundTouch", "Lifestyle SoundTouch", "stationary", "idle_online", ["lifestyle", "cinemate"], {
            "battery_supported": False, "wifi_supported": True, "ethernet_supported": True, "multiroom_supported": True,
            "power_key_supported": True, "standby_wakeup_supported": True, "source_query_supported": True,
            "service_availability_supported": True, "now_playing_supported": True, "volume_supported": True,
            "zone_supported": True, "safe_auto_power": True, "safe_auto_preset_recovery": True, "safe_background_polling": True,
        }, "Home-theater capabilities are firmware dependent and require read-back."),
        ModelProfile("unknown_soundtouch", "Unbekanntes SoundTouch-Gerät", "unknown", "unknown", "standby", ["soundtouch"], {
            "battery_supported": None, "display_supported": None, "wifi_supported": None, "preset_buttons_supported": None,
            "preset_write_supported": None, "multiroom_supported": None, "power_key_supported": False,
            "standby_wakeup_supported": False, "source_query_supported": None, "service_availability_supported": None,
            "now_playing_supported": None, "volume_supported": None, "zone_supported": None, "safe_auto_power": False,
            "safe_auto_preset_recovery": False, "safe_background_polling": False,
            "telnet_reboot_supported": False, "standby_clock_recovery_supported": False,
            "battery_feature_removed": True,
        }, "Unknown models use safe defaults until capabilities are confirmed or overridden."),
    ]
    return [
        {
            "model_key": model.key,
            "product_name": model.product,
            "model_family": model.family,
            "device_class": model.device_class,
            "recommended_polling_profile": model.polling,
            "aliases_json": json.dumps(model.aliases),
            "capabilities_json": json.dumps(model.capabilities),
            "known_limitations": model.limitations,
        }
        for model in models
    ]


def _telnet_defaults() -> list[dict[str, object]]:
    return [
        {
            "profile_key": "unknown_unsupported",
            "model_family": "unknown",
            "firmware_family": "",
            "command_port": 23,
            "telnet_reachable": False,
            "telnet_reboot_supported": False,
            "standby_clock_recovery_supported": False,
            "reboot_command_key": "",
            "standby_clock_command_key": "",
            "commands_json": json.dumps({}, ensure_ascii=False),
            "evidence": "Safe fallback for unknown SoundTouch models and firmware.",
            "limitations": "No command is sent until a model/firmware profile is verified.",
        },
        {
            "profile_key": "wave_soundtouch_iv_fw27_cli17000",
            "model_family": "Wave SoundTouch",
            "firmware_family": "27.0.x",
            "command_port": 17000,
            "telnet_reachable": True,
            "telnet_reboot_supported": True,
            "standby_clock_recovery_supported": False,
            "reboot_command_key": "sys_reboot",
            "standby_clock_command_key": "",
            "commands_json": json.dumps({"sys_reboot": "sys reboot"}, ensure_ascii=False),
            "evidence": "Local SoundTouch firmware notes document CLI 17000 `sys reboot` with post-reboot verification.",
            "limitations": "Only auto-selected for Wave SoundTouch devices on 27.0.x-like firmware text; all other firmware remains unsupported until verified.",
        },
    ]


def _upsert_catalog(
    connection: Connection, table_name: str, key: str, rows: list[dict[str, object]]
) -> None:
    table = Base.metadata.tables[table_name]
    insert_row = insert(table).values(created_at=func.current_timestamp(), updated_at=func.current_timestamp())
    # Only update fields owned by the catalog, never user notes, generation,
    # creation times or device overrides. IS DISTINCT FROM also repairs NULLs.
    changes = {name: insert_row.excluded[name] for name in rows[0] if name != key}
    statement = insert_row.on_conflict_do_update(
        index_elements=[table.c[key]],
        set_={**changes, "updated_at": func.current_timestamp()},
        where=or_(*(table.c[name].is_distinct_from(value) for name, value in changes.items())),
    )
    connection.execute(statement, rows)


def seed_profile_catalog(bind: Engine) -> None:
    with bind.begin() as connection:
        _upsert_catalog(connection, "device_model_definitions", "model_key", _model_defaults())
        _upsert_catalog(connection, "telnet_device_profiles", "profile_key", _telnet_defaults())
