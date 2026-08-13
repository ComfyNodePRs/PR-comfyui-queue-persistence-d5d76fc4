import json

from aiohttp import web

import execution
import nodes
from server import PromptServer

from .snapshot import (
    SnapshotError,
    delete_saved_queue,
    list_saved_queues,
    open_queue_directory,
    read_saved_queue,
    save_and_stop_queue,
    save_queue,
)


ROUTE_PREFIX = "/queue-persistence"


def _error_response(error, status=400):
    return web.json_response({"error": str(error)}, status=status)


def _queue_directory(request):
    try:
        path = PromptServer.instance.user_manager.get_request_user_filepath(request, "queues", create_dir=False)
    except KeyError as error:
        raise SnapshotError("Unknown ComfyUI user") from error
    if path is None:
        raise SnapshotError("Queue folder is unavailable")
    return path


def _workflow_directory(request):
    try:
        return PromptServer.instance.user_manager.get_request_user_filepath(request, "workflows", create_dir=False)
    except KeyError:
        return None


async def _request_name(request):
    try:
        data = await request.json()
    except (json.JSONDecodeError, TypeError):
        raise SnapshotError("Request body must be JSON")
    if not isinstance(data, dict):
        raise SnapshotError("Request body must be a JSON object")
    return data.get("name")


def _saved_response(queue_id, snapshot):
    return web.json_response({
        "queue": {
            "id": queue_id,
            "name": snapshot["name"],
            "created_at": snapshot["created_at"],
            "item_count": len(snapshot["items"]),
            "running_item_count": snapshot.get("running_item_count", 0),
        }
    })


@PromptServer.instance.routes.get(f"{ROUTE_PREFIX}/queues")
async def get_saved_queues(request):
    try:
        queues = list_saved_queues(
            _queue_directory(request),
            sensitive_keys=execution.SENSITIVE_EXTRA_DATA_KEYS,
            workflow_directory=_workflow_directory(request),
        )
    except SnapshotError as error:
        return _error_response(error)
    return web.json_response({"queues": queues})


@PromptServer.instance.routes.post(f"{ROUTE_PREFIX}/queues")
async def save_pending_queue(request):
    try:
        queue_id, snapshot = save_queue(
            PromptServer.instance.prompt_queue,
            _queue_directory(request),
            await _request_name(request),
            sensitive_keys=execution.SENSITIVE_EXTRA_DATA_KEYS,
        )
    except SnapshotError as error:
        return _error_response(error)
    return _saved_response(queue_id, snapshot)


@PromptServer.instance.routes.post(f"{ROUTE_PREFIX}/save-stop")
async def save_stop_pending_queue(request):
    try:
        queue_id, snapshot = save_and_stop_queue(
            PromptServer.instance.prompt_queue,
            _queue_directory(request),
            await _request_name(request),
            sensitive_keys=execution.SENSITIVE_EXTRA_DATA_KEYS,
            interrupt=nodes.interrupt_processing,
        )
    except SnapshotError as error:
        return _error_response(error)
    return _saved_response(queue_id, snapshot)


@PromptServer.instance.routes.get(f"{ROUTE_PREFIX}/queues/{{queue_id}}")
async def get_saved_queue(request):
    try:
        snapshot = read_saved_queue(
            _queue_directory(request),
            request.match_info["queue_id"],
            sensitive_keys=execution.SENSITIVE_EXTRA_DATA_KEYS,
        )
    except SnapshotError as error:
        return _error_response(error, status=404 if str(error) == "Saved queue not found" else 400)
    return web.json_response(snapshot)


@PromptServer.instance.routes.delete(f"{ROUTE_PREFIX}/queues/{{queue_id}}")
async def delete_queue(request):
    try:
        delete_saved_queue(_queue_directory(request), request.match_info["queue_id"])
    except SnapshotError as error:
        return _error_response(error, status=404 if str(error) == "Saved queue not found" else 400)
    return web.Response(status=204)


@PromptServer.instance.routes.post(f"{ROUTE_PREFIX}/open-folder")
async def open_queue_folder(request):
    try:
        open_queue_directory(_queue_directory(request))
    except SnapshotError as error:
        return _error_response(error)
    return web.Response(status=204)
