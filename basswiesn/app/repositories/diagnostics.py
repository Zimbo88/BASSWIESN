"""Database-only projections for diagnostic views and captured device evidence."""

from sqlalchemy.orm import Session

from basswiesn.app.models import (
    ConfigBackup,
    DeviceActionJournal,
    DeviceInteraction,
    RequestLog,
    SystemBackup,
    TelemetryEvent,
    WebhookEndpoint,
)


class DiagnosticsRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def latest_capture(self, device_id: str, suffix: str) -> ConfigBackup | None:
        return (
            self.session.query(ConfigBackup)
            .filter(ConfigBackup.device_id == device_id, ConfigBackup.path.endswith(suffix))
            .order_by(ConfigBackup.created_at.desc())
            .first()
        )

    def http_capture_count(self, device_id: str) -> int:
        return self.session.query(ConfigBackup).filter(
            ConfigBackup.device_id == device_id,
            ConfigBackup.path.like("radio-log/%/http%"),
        ).count()

    def log_counts(self) -> dict[str, int]:
        return {
            "request_logs": self.session.query(RequestLog).count(),
            "telemetry_logs": self.session.query(TelemetryEvent).count(),
        }

    def clear_logs(self) -> dict[str, int]:
        """Keep captures and backups independent of log maintenance."""
        return {
            "request_logs": self.session.query(RequestLog).delete(synchronize_session=False),
            "telemetry_logs": self.session.query(TelemetryEvent).delete(synchronize_session=False),
        }

    def telemetry(self, limit: int = 1000) -> list[TelemetryEvent]:
        return self.session.query(TelemetryEvent).order_by(TelemetryEvent.ts.desc()).limit(min(limit, 1000)).all()

    def journal(self, device_id: str, limit: int) -> list[DeviceActionJournal]:
        return (
            self.session.query(DeviceActionJournal)
            .filter(DeviceActionJournal.device_id == device_id)
            .order_by(DeviceActionJournal.ts.desc())
            .limit(min(max(limit, 1), 500))
            .all()
        )

    def interactions(self, device_id: str, limit: int) -> list[DeviceInteraction]:
        query = self.session.query(DeviceInteraction)
        if device_id:
            query = query.filter(DeviceInteraction.device_id == device_id)
        return query.order_by(DeviceInteraction.started_at.desc()).limit(limit).all()

    def webhooks(self) -> list[WebhookEndpoint]:
        return self.session.query(WebhookEndpoint).order_by(WebhookEndpoint.id).all()

    def webhook(self, endpoint_id: int) -> WebhookEndpoint | None:
        return self.session.query(WebhookEndpoint).filter(WebhookEndpoint.id == endpoint_id).one_or_none()

    def backups(self) -> list[SystemBackup]:
        return self.session.query(SystemBackup).order_by(SystemBackup.created_at.desc()).limit(100).all()

    def has_backup_receipt(self, digest: str, size: int) -> bool:
        return self.session.query(SystemBackup.id).filter_by(
            sha256=digest, size_bytes=size, quick_check="ok",
        ).first() is not None
