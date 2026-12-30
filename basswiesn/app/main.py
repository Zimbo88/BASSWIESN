from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
import asyncio
from datetime import UTC, datetime
from enum import Enum
import json
import logging

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session
from starlette.middleware.base import RequestResponseEndpoint

from basswiesn.app.config import get_settings, is_safe_radio_host
from basswiesn.app.core.errors import install_exception_handlers
from basswiesn.app.core.runtime_probe import Listener
from basswiesn.app.core.frontend_assets import static_revision
from basswiesn.app.core.web_views import render_index, render_remote
from basswiesn.app.core.admin_boundary import install_admin_boundary
from basswiesn.app.core.admin_protocols import device_routes
from basswiesn.app.core.request_context import diagnostic_host, install_request_observability, route_template
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.services.config_rewrite import HOSTS_DOMAINS
from basswiesn.app.services.alarm_engine import alarm_engine_loop
from basswiesn.app.services.zone_start import start_zone
from basswiesn.app.services.playback_keepalive import playback_keepalive_loop
from basswiesn.app.services.research_runtime import ResearchRuntime
from basswiesn.app.services.legacy_setup_jobs import PreviewOwner
from basswiesn.app.db import init_db, SessionLocal
from basswiesn.app.models import RuntimeState, utc_now
from basswiesn.app.services.playback_state import reconcile_open_play_history
from basswiesn.app.services.filesystem_contract import ensure_runtime_directories
from basswiesn.app.services.live_radio_reconnect import LiveRadioReconnect
from basswiesn.app.services.radio_reboots import RadioRebootManager
from basswiesn.app.services.station_metadata import StationMetadataCollector
from basswiesn.app.services.task_registry import primary_workers, start_owned_task, stop_owned_task
from basswiesn.app.services.setup_rebuild.job_runner import SetupJobRunner
from basswiesn.app.api import routes_devices
from basswiesn.app.routers import lab_buttons, lab_diary, lab_reception, lab_routines, lab_scenes, lab_tools, lab_weather
from basswiesn.app.routers import admin_auth, api_tokens, airplay_bridge, api, catalogs, cloud, debug, devices, dlna, firmware_lab, fulltest, lab_learning, lab_workbench, media, multiroom, native_media, radio_reboots, research_state, setup, setup_rebuild, smart_lab, stations_presets, telemetry, update_admin
from basswiesn.app.routers import announcement_lab, audio_lab, providers, radio_patches, radio_watch, stereo_lab
from basswiesn.app.routers import ma_player, provider_observation, room_favorites, system_api

logger = logging.getLogger(__name__)


def _duplicate_contract_routes(app: FastAPI) -> list[dict[str, object]]:
    target = "/api/devices/{device_id}/telnet/reboot"
    matches: list[dict[str, object]] = []
    for route in app.routes:
        candidates: list[tuple[object, str]] = [(route, "")]
        included = getattr(route, "original_router", None)
        if included is not None:
            context = getattr(route, "include_context", None)
            prefix = getattr(context, "prefix", "")
            candidates = [(item, prefix) for item in getattr(included, "routes", [])]
        for item, prefix in candidates:
            item_path = getattr(item, "path", "")
            full_path = item_path if item_path.startswith(prefix or "\0") else f"{prefix}{item_path}"
            if full_path != target:
                continue
            matches.append({"path": target, "methods": sorted(getattr(item, "methods", set())), "handler": getattr(getattr(item, "endpoint", None), "__name__", "unknown")})
    return matches if len(matches) > 1 else []


class RuntimeRole(Enum):
    WEB = "web"
    HTTPS = "https"
    CLOUD = "cloud"
    DIAGNOSTICS = "diagnostics"


def _start_workers(stack: AsyncExitStack, runtime: ResearchRuntime, reboots: RadioRebootManager) -> None:
    from basswiesn.app.services.lab_routine_runner import routine_loop
    from basswiesn.app.services.setup_rebuild.coordinator import get_coordinator

    signals: list[asyncio.Event] = []

    def start_loop(name: str, loop: Callable[[asyncio.Event], Awaitable[object]]) -> None:
        stop = asyncio.Event()
        start_owned_task(name, lambda: loop(stop), stop_event=stop)
        stack.push_async_callback(stop_owned_task, name)
        signals.append(stop)

    try:
        start_loop("radio_reboot_scheduler", reboots.loop)
        if get_settings().playback_keepalive_enabled:
            start_loop("playback_keepalive", lambda stop: playback_keepalive_loop(stop, research_runtime=runtime))
        start_loop("alarm_engine", lambda stop: alarm_engine_loop(stop, start_zone=start_zone))
        start_loop("lab_routines", routine_loop)
        if get_settings().request_log_auto_prune:
            from basswiesn.app.services.request_retention import retention_loop

            start_loop("request_log_retention", retention_loop)
        # This one-shot job reviews the durable lease and flags interrupted setup
        # for explicit review. Never replay a possibly already-applied radio write.
        coordinator = get_coordinator()
        start_owned_task("setup_review", lambda: coordinator.resume_pending_jobs(attempts=21))
        stack.push_async_callback(stop_owned_task, "setup_review")
    finally:
        # Signal every acquired scheduler and its independent reboot batches
        # before awaiting any one of them, including after a partial startup.
        for stop in signals:
            stack.callback(stop.set)
        stack.callback(reboots.request_stop)


def _finish_listener(service: str, boot_ts: datetime) -> None:
    write_masterlog("server_shutdown", service=service, runtime_seconds=int((datetime.now(UTC) - boot_ts).total_seconds()))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    role = getattr(app.state, "runtime_role", None)
    live = not settings.update_validation_mode
    primary = role is RuntimeRole.WEB and live and getattr(app.state, "starts_background_tasks", False)
    async with AsyncExitStack() as stack:
        # Register cleanup at acquisition, before the next await. A failed
        # startup or shutdown hook must not strand the other workers.
        if primary:
            stack.enter_context(primary_workers())
        ensure_runtime_directories(settings.data_dir)
        if not getattr(app.state, "database_schema_prepared", False):
            init_db()
        duplicate_routes = _duplicate_contract_routes(app)
        if duplicate_routes:
            logger.warning("Duplicate legacy route contract remains mounted: %s", duplicate_routes)
            write_masterlog("duplicate_route_contract", routes=duplicate_routes)
        # All listeners share the database. Only the live web application
        # owns the installation clock, even when polling is disabled.
        boot_ts = datetime.now(UTC)
        stack.callback(_finish_listener, app.title, boot_ts)
        if live and role is RuntimeRole.WEB:
            with SessionLocal() as db:
                repaired = reconcile_open_play_history(db)
                write_masterlog("play_history_startup_reconciliation", repaired=repaired)
            _record_server_boot(app.title, boot_ts)
            stack.callback(_record_server_shutdown, app.title, boot_ts)
        logger.info("BASSWIESN application version: %s", settings.version)
        write_masterlog("application_version", message=f"BASSWIESN application version: {settings.version}", version=settings.version)
        write_masterlog("app_start", service=app.title, version=settings.version)
        write_masterlog("server_boot", service=app.title, version=settings.version)

        runtime = ResearchRuntime(lambda: SessionLocal())
        stack.push_async_callback(runtime.shutdown)
        app.state.research_runtime = runtime
        app.state.live_radio_reconnect = None
        app.state.station_metadata_collector = None
        app.state.radio_reboots = None
        app.state.setup_jobs = None
        app.state.setup_previews = None
        if live and role is RuntimeRole.CLOUD:
            # One-shot work requires an incoming provider request. Enabling
            # this listener never starts a poller or contacts a radio.
            collector = StationMetadataCollector(lambda: SessionLocal())
            stack.push_async_callback(collector.shutdown)
            app.state.station_metadata_collector = collector
            # ExitStack runs in reverse. Cancel pending radio selections
            # before waiting for a read-only metadata probe to finish.
            reconnect = LiveRadioReconnect(lambda: SessionLocal())
            stack.push_async_callback(reconnect.shutdown)
            app.state.live_radio_reconnect = reconnect
            runtime.enable_event_tasks()
        elif live and role in (RuntimeRole.WEB, RuntimeRole.HTTPS):
            reboots = RadioRebootManager(lambda: SessionLocal())
            stack.push_async_callback(reboots.shutdown)
            app.state.radio_reboots = reboots
            app.state.setup_jobs = SetupJobRunner()
            stack.push_async_callback(app.state.setup_jobs.shutdown)
            app.state.setup_previews = PreviewOwner()
            stack.push_async_callback(app.state.setup_previews.shutdown)
            if primary:
                # Restore local state before starting schedulers. No discovery,
                # provider catch-up burst or hardware test during startup.
                await runtime.start()
                _start_workers(stack, runtime, reboots)
            else:
                # Passive web and HTTPS listeners can own manual batches too.
                stack.callback(reboots.request_stop)
            # Ask setup to stop at the next checkpoint before awaiting an
            # unrelated scheduler or preview. Its regular shutdown still drains it.
            stack.callback(app.state.setup_jobs.request_stop)
        yield


def _server_counters(db: Session, *keys: str) -> dict[str, RuntimeState]:
    # Insert first, in the same transaction as the read/update: other
    # listeners may be booting against the same SQLite database.
    timestamp = utc_now().isoformat(" ")
    db.execute(
        sql_text("INSERT OR IGNORE INTO runtime_state (key, value, updated_at) VALUES (:key, '', :updated_at)"),
        [{"key": key, "updated_at": timestamp} for key in keys],
    )
    return {row.key: row for row in db.query(RuntimeState).filter(RuntimeState.key.in_(keys))}


def _record_server_boot(service: str, boot_ts: datetime) -> None:
    db = SessionLocal()
    try:
        counters = _server_counters(db, "server:first_boot", "server:restart_count",
                                    "server:last_boot", "server:last_service")
        first = counters["server:first_boot"]
        if not first.value:
            first.value = boot_ts.isoformat()
        count = counters["server:restart_count"]
        count.value = str(int(count.value or "0") + 1)
        counters["server:last_boot"].value = boot_ts.isoformat()
        counters["server:last_service"].value = service
        db.commit()
    finally:
        db.close()


def _record_server_shutdown(service: str, boot_ts: datetime) -> None:
    db = SessionLocal()
    try:
        runtime = max(0, int((datetime.now(UTC) - boot_ts).total_seconds()))
        counters = _server_counters(db, "server:total_runtime_seconds", "server:last_shutdown", "server:last_checkpoint")
        total = counters["server:total_runtime_seconds"]
        total_seconds = int(total.value or "0") + runtime
        total.value = str(total_seconds)
        shutdown = utc_now().isoformat()
        counters["server:last_shutdown"].value = shutdown
        counters["server:last_checkpoint"].value = json.dumps({"service": service, "runtime_seconds": runtime, "ts": shutdown})
        db.commit()
        write_masterlog("server_runtime_checkpoint", service=service, runtime_seconds=runtime, total_runtime_seconds=total_seconds)
    finally:
        db.close()


def _allow_local_browser_clients(app: FastAPI) -> None:
    settings = get_settings()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:1328",
            "http://localhost:1328",
            settings.web_base_url.rstrip("/"),
        ],
        allow_origin_regex=rf"^https?://(?:127\.0\.0\.1|localhost|10(?:\.\d{{1,3}}){{3}}|192\.168(?:\.\d{{1,3}}){{2}}):{settings.web_port}$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def _mount_web_cloud_compat(app: FastAPI) -> None:
    """Serve Bose cloud compatibility paths on the WebGUI port without catchall."""

    app.add_api_route("/streaming/sourceproviders", cloud.streaming_sourceproviders, methods=["GET"])
    app.add_api_route("/streaming/provider-discovery", cloud.provider_discovery, methods=["GET"])
    app.add_api_route("/bmx/registry/v1/introspect", cloud.provider_discovery, methods=["GET"])
    app.add_api_route("/streaming/support/power_on", cloud.streaming_power_on, methods=["POST"])
    app.add_api_route("/streaming/device/{device_id}/streaming_token", cloud.streaming_token, methods=["GET"])
    app.add_api_route("/v1/blacklist/{device_id}", cloud.device_blacklist, methods=["GET"])
    app.add_api_route("/v1/blacklist/{device_id}", cloud.device_blacklist, methods=["POST"])
    app.add_api_route("/streaming/account/{account_id}/full", cloud.streaming_account_full, methods=["GET"])
    app.add_api_route("/streaming/account/{account_id}/provider_settings", cloud.streaming_provider_settings, methods=["GET"])
    app.add_api_route("/serviceSettings", cloud.service_settings, methods=["GET"])
    app.add_api_route("/serviceSettings", cloud.service_settings, methods=["POST"])
    app.add_api_route("/getServiceSettings", cloud.service_settings, methods=["GET"])
    app.add_api_route("/getServiceSettings", cloud.service_settings, methods=["POST"])
    app.add_api_route("/stationInfo", cloud.station_info, methods=["GET"])
    app.add_api_route("/setMusicServiceAccount", cloud.set_music_service_account, methods=["POST"])
    app.add_api_route("/setMusicServiceOAuthAccount", cloud.set_music_service_oauth_account, methods=["POST"])
    app.add_api_route("/group", cloud.group_state, methods=["GET"])
    app.add_api_route("/group/create", cloud.group_create, methods=["POST"])
    app.add_api_route("/group/update", cloud.group_update, methods=["POST"])
    app.add_api_route("/group/delete", cloud.group_delete, methods=["POST"])
    app.add_api_route("/streaming/account/{account_id}/device/", cloud.streaming_add_device, methods=["POST"], status_code=201)
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}", cloud.streaming_get_device, methods=["GET"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}", cloud.streaming_put_device, methods=["PUT"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}", cloud.streaming_delete_device, methods=["DELETE"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}/heartbeat", cloud.streaming_device_keepalive, methods=["POST"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}/keepalive", cloud.streaming_device_keepalive, methods=["POST"])
    app.add_api_route("/streaming/account/{account_id}/sources", cloud.streaming_account_sources, methods=["GET"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}/presets", cloud.streaming_device_presets, methods=["GET"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}/recents", cloud.streaming_device_recents, methods=["GET"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}/recent", cloud.streaming_device_recent, methods=["POST"], status_code=201, response_class=Response)
    app.add_api_route("/streaming/account/{account_id}/presets/all", cloud.streaming_account_presets, methods=["GET"])
    app.add_api_route("/core02/svc-bmx-adapter-orion/prod/orion/token", cloud.orion_token, methods=["POST"])
    app.add_api_route("/core02/svc-bmx-adapter-orion/prod/orion/station", cloud.orion_station, methods=["GET"])
    app.add_api_route("/bmx/registry/v1/services", cloud.bmx_registry, methods=["GET"])
    app.add_api_route("/bmx/registry/v1/servicesAvailability", cloud.bmx_services_availability, methods=["GET"])
    app.add_api_route("/bmx/registry/servicesAvailability", cloud.bmx_services_availability, methods=["GET"])
    app.add_api_route("/bmx/orion/now-playing", cloud.now_playing, methods=["GET"])
    app.add_api_route("/bmx/orion/now-playing/station/{station_id}", cloud.now_playing, methods=["GET"])
    app.add_api_route("/bmx/orion/reporting", cloud.reporting, methods=["POST"])
    app.add_api_route("/bmx/orion/reporting/station/{station_id}", cloud.reporting, methods=["POST"])
    app.add_api_route("/bmx/tunein/v1/playback/station/{station_id}", cloud.bmx_tunein_station, methods=["GET"])
    app.add_api_route("/bmx/tunein/v1/now-playing/station/{station_id}", cloud.bmx_tunein_station, methods=["GET"])
    app.add_api_route("/bmx/tunein/v1/reporting/station/{station_id}", cloud.bmx_tunein_station, methods=["POST"])
    app.add_api_route("/bmx/tunein/v1/favorite/{station_id}", cloud.bmx_tunein_station, methods=["GET"])
    app.add_api_route("/bmx/tunein/v1/favorite/{station_id}", cloud.bmx_tunein_station, methods=["POST"])
    app.add_api_route("/bmx/radiobrowser/v1/playback/station/{uuid}", cloud.bmx_radiobrowser_station, methods=["GET"])
    app.add_api_route("/bmx/radiobrowser/v1/now-playing/station/{uuid}", cloud.bmx_radiobrowser_station, methods=["GET"])
    app.add_api_route("/bmx/radiobrowser/v1/reporting/station/{uuid}", cloud.bmx_radiobrowser_station, methods=["POST"])
    app.add_api_route("/bmx/resolve", cloud.bmx_resolve, methods=["GET"])
    app.add_api_route("/bmx/resolve", cloud.bmx_resolve, methods=["POST"])
    app.add_api_route("/v1/systems/devices/{device_id}/presets", cloud.marge_presets, methods=["GET"])
    app.add_api_route("/v1/systems/devices/{device_id}/sources", cloud.marge_sources, methods=["GET"])
    app.add_api_route("/v1/systems/devices/{device_id}", cloud.marge_full, methods=["GET"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}/preset/{button}", cloud.put_preset, methods=["PUT"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}/presets/{button}", cloud.put_preset, methods=["PUT"])
    app.add_api_route("/streaming/account/{account_id}/device/{device_id}/presets/{button}", cloud.put_preset, methods=["POST"])


def create_web_app(*, title: str = "basswiesn WebGUI", background_tasks: bool = True,
                   role: RuntimeRole = RuntimeRole.WEB) -> FastAPI:
    if role not in (RuntimeRole.WEB, RuntimeRole.HTTPS):
        raise ValueError("web listener role required")
    app = FastAPI(title=title, lifespan=lifespan)
    app.state.runtime_role = role
    _mount_minimal_health(app, "web")
    app.state.starts_background_tasks = background_tasks and role is RuntimeRole.WEB
    install_exception_handlers(app)
    _allow_local_browser_clients(app)

    @app.middleware("http")
    async def cache_policy(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        path = request.url.path
        content_type = response.headers.get("content-type", "")
        if path == "/api/health":
            response.headers["Cache-Control"] = "no-store"
        elif "text/html" in content_type:
            response.headers["Cache-Control"] = "no-cache"
        elif path.startswith("/static/"):
            response.headers["Cache-Control"] = (
                "public, max-age=31536000, immutable"
                if request.query_params.get("asset") == static_revision() else "no-cache"
            )
        return response

    app.mount("/static", StaticFiles(directory="basswiesn/app/static"), name="static")
    public_assets = app.routes[-1]
    app.include_router(admin_auth.router)
    app.include_router(api_tokens.router)
    app.include_router(providers.router)
    app.include_router(room_favorites.router)
    app.include_router(provider_observation.router)
    app.include_router(ma_player.router)
    app.include_router(routes_devices.router)
    app.include_router(system_api.router, prefix="/api", tags=["api"])
    app.include_router(api.router)
    app.include_router(media.router)
    app.include_router(update_admin.router)
    app.include_router(dlna.router)
    app.include_router(lab_workbench.router)
    app.include_router(lab_diary.router)
    app.include_router(lab_buttons.router)
    app.include_router(lab_reception.router)
    app.include_router(lab_scenes.router)
    app.include_router(lab_tools.router)
    app.include_router(lab_weather.router)
    app.include_router(lab_routines.router)
    app.include_router(firmware_lab.router)
    app.include_router(audio_lab.router)
    app.include_router(stereo_lab.router)
    app.include_router(announcement_lab.router)
    app.include_router(radio_watch.router)
    app.include_router(native_media.router)
    app.include_router(smart_lab.router)
    app.include_router(lab_learning.router)
    app.include_router(radio_patches.router)
    app.include_router(fulltest.router)
    app.include_router(stations_presets.router)
    app.include_router(multiroom.router)
    app.include_router(setup.router)
    app.include_router(setup_rebuild.router)
    app.include_router(catalogs.router)
    app.include_router(telemetry.router)
    app.include_router(devices.router)
    app.include_router(research_state.router)
    app.include_router(radio_reboots.router)
    app.include_router(airplay_bridge.router)

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return render_index(get_settings())

    @app.get("/remote/{device_id}", response_class=HTMLResponse)
    async def remote(device_id: str) -> str:
        return render_remote(get_settings(), device_id)

    # Some radios keep an old/wrong cloud port during recovery. Register only
    # known Bose cloud paths on the WebGUI port, without the cloud catchall.
    _mount_web_cloud_compat(app)
    install_admin_boundary(app, settings=get_settings(), listener="web",
                           anonymous=[public_assets, *device_routes(app.routes)], login=admin_auth.router.routes)
    install_request_observability(app, listener="web")
    return app


def create_cloud_app() -> FastAPI:
    app = FastAPI(title="basswiesn Cloud Emulator", lifespan=lifespan)
    app.state.runtime_role = RuntimeRole.CLOUD
    _mount_minimal_health(app, "cloud")
    install_exception_handlers(app)

    @app.middleware("http")
    async def log_cloud_errors(request: Request, call_next: RequestResponseEndpoint) -> Response:
        raw_host = request.headers.get("host", "")[:255]
        host = raw_host.rsplit(":", 1)[0].strip("[]").lower()
        settings = get_settings()
        known_hosts = {item.lower() for item in HOSTS_DOMAINS}
        known_hosts.update({"localhost", "127.0.0.1", settings.lan_host.lower()})
        if host and host not in known_hosts and not is_safe_radio_host(host):
            # Don't copy arbitrary referers, user agents or request targets
            # into diagnostics. Only a hostname is useful for routing triage.
            recorded_host = diagnostic_host(request.headers.get("host", ""))
            write_masterlog("unknown_host_detected", host=recorded_host)
            write_masterlog("unknown_hosts_detected", count=1, hosts=[recorded_host])
        response = await call_next(request)
        if response.status_code >= 400:
            write_masterlog(
                "cloud_request_error",
                method=request.method,
                path=route_template(request.scope),
                status_code=response.status_code,
            )
        return response
    _allow_local_browser_clients(app)
    # Registry asset URLs point at the cloud port because that is the host the
    # radios can reach. Serve the small provider icon set there as well.
    app.mount("/static", StaticFiles(directory="basswiesn/app/static"), name="cloud-static")
    public_assets = app.routes[-1]
    media_dir = get_settings().data_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=str(media_dir)), name="media")
    playback_assets = app.routes[-1]
    app.include_router(dlna.relay_router)
    app.include_router(stereo_lab.relay_router)
    app.include_router(announcement_lab.relay_router)
    app.include_router(cloud.router)
    install_admin_boundary(app, settings=get_settings(), listener="cloud",
                           anonymous=[public_assets, playback_assets, *dlna.relay_router.routes,
                                      *stereo_lab.relay_router.routes, *announcement_lab.relay_router.routes,
                                      *device_routes(cloud.router.routes)])
    install_request_observability(app, listener="cloud")
    return app


def create_debug_app() -> FastAPI:
    app = FastAPI(title="basswiesn Diagnostics", lifespan=lifespan)
    app.state.runtime_role = RuntimeRole.DIAGNOSTICS
    _mount_minimal_health(app, "debug")
    install_exception_handlers(app)
    _allow_local_browser_clients(app)
    app.include_router(debug.router)
    install_admin_boundary(app, settings=get_settings(), listener="debug", anonymous=[])
    install_request_observability(app, listener="debug")
    return app


def _mount_minimal_health(app: FastAPI, listener: Listener) -> None:
    """Register before deferred routers so a cold probe builds only its own routes."""
    @app.get("/live", include_in_schema=False, response_model=None)
    def live() -> dict[str, bool]:
        return {"live": True}

    @app.get("/ready", include_in_schema=False)
    def ready(request: Request) -> JSONResponse:
        # Never read provider/radio state or expose configuration to health probes.
        from basswiesn.app.core import runtime_probe
        internal = runtime_probe.HEADER in request.headers
        if internal and not runtime_probe.authorized(request):
            return JSONResponse({"ready": False}, status_code=403, headers={"Cache-Control": "no-store"})
        try:
            with SessionLocal() as db:
                db.execute(sql_text("SELECT 1 FROM schema_migrations LIMIT 1"))
            body: dict[str, object] = {"ready": True}
            if internal:
                body.update(runtime_probe.attestation(listener))
            return JSONResponse(body, headers={"Cache-Control": "no-store"})
        except Exception:
            return JSONResponse({"ready": False}, status_code=503, headers={"Cache-Control": "no-store"})

    # Bind exemptions to these exact route objects, never to names that another
    # handler might shadow or reuse later.
    app.state.public_health_routes = tuple(app.routes[-2:])


web_app = create_web_app()
https_app = create_web_app(title="basswiesn HTTPS WebGUI", background_tasks=False, role=RuntimeRole.HTTPS)
cloud_app = create_cloud_app()
debug_app = create_debug_app()
app = web_app
