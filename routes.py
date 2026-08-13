from aiohttp import web

import execution
from server import PromptServer

from .snapshot import SnapshotError, export_queue, parse_snapshot, save_and_stop_queue


ROUTE_PREFIX = "/queue-persistence"


def _download_response(snapshot, data):
    created_at = snapshot["created_at"].replace(":", "-")
    filename = f"comfyui-queue-{created_at}.json"
    return web.Response(
        body=data,
        content_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Queue-Persistence-Items": str(len(snapshot["items"])),
        },
    )


def _error_response(error):
    return web.json_response({"error": str(error)}, status=400)


@PromptServer.instance.routes.get(f"{ROUTE_PREFIX}/export")
async def export_pending_queue(request):
    try:
        snapshot, data = export_queue(
            PromptServer.instance.prompt_queue,
            sensitive_keys=execution.SENSITIVE_EXTRA_DATA_KEYS,
        )
    except SnapshotError as error:
        return _error_response(error)
    return _download_response(snapshot, data)


@PromptServer.instance.routes.post(f"{ROUTE_PREFIX}/save-stop")
async def save_stop_pending_queue(request):
    try:
        snapshot, data = save_and_stop_queue(
            PromptServer.instance.prompt_queue,
            sensitive_keys=execution.SENSITIVE_EXTRA_DATA_KEYS,
        )
    except SnapshotError as error:
        return _error_response(error)
    return _download_response(snapshot, data)


@PromptServer.instance.routes.post(f"{ROUTE_PREFIX}/validate")
async def validate_queue_snapshot(request):
    try:
        snapshot = parse_snapshot(
            await request.read(),
            sensitive_keys=execution.SENSITIVE_EXTRA_DATA_KEYS,
        )
    except SnapshotError as error:
        return _error_response(error)
    return web.json_response({"valid": True, "item_count": len(snapshot["items"])})
