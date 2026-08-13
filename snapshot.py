import copy
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


SNAPSHOT_FORMAT = "comfyui-queue-snapshot"
SNAPSHOT_VERSION = 1
TRANSIENT_EXTRA_DATA_KEYS = frozenset(("client_id", "create_time"))
QUEUE_ID_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,119}\.json")


class SnapshotError(ValueError):
    pass


def _created_at():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _queue_item_sort_key(item):
    return (item[0], item[1])


def _snapshot_item(item, order, sensitive_keys):
    if not isinstance(item, (tuple, list)) or len(item) < 5:
        raise SnapshotError("Unsupported ComfyUI queue item representation")

    extra_data = copy.deepcopy(item[3])
    if not isinstance(extra_data, dict):
        raise SnapshotError("Queue item extra_data must be an object")
    for key in TRANSIENT_EXTRA_DATA_KEYS.union(sensitive_keys):
        extra_data.pop(key, None)

    return {
        "order": order,
        "original_prompt_id": item[1],
        "prompt": copy.deepcopy(item[2]),
        "extra_data": extra_data,
        # PromptQueue retains the validated output targets, not the original
        # partial_execution_targets request. Reusing them preserves execution.
        "partial_execution_targets": copy.deepcopy(item[4]),
    }


def build_snapshot(pending, running=(), sensitive_keys=()):
    ordered_running = list(running)
    ordered_pending = sorted(pending, key=_queue_item_sort_key)
    queue_items = ordered_running + ordered_pending
    snapshot = {
        "format": SNAPSHOT_FORMAT,
        "version": SNAPSHOT_VERSION,
        "created_at": _created_at(),
        "running_item_count": len(ordered_running),
        "items": [
            _snapshot_item(item, order, frozenset(sensitive_keys))
            for order, item in enumerate(queue_items)
        ],
    }
    validate_snapshot(snapshot, sensitive_keys=sensitive_keys)
    return snapshot


def validate_snapshot(snapshot, sensitive_keys=()):
    if not isinstance(snapshot, dict):
        raise SnapshotError("Snapshot root must be an object")
    if snapshot.get("format") != SNAPSHOT_FORMAT:
        raise SnapshotError("Not a ComfyUI queue snapshot")
    if snapshot.get("version") != SNAPSHOT_VERSION:
        raise SnapshotError(f"Unsupported queue snapshot version: {snapshot.get('version')!r}")
    if not isinstance(snapshot.get("created_at"), str):
        raise SnapshotError("Snapshot created_at must be a string")
    if "name" in snapshot and (not isinstance(snapshot["name"], str) or not snapshot["name"].strip() or len(snapshot["name"]) > 100):
        raise SnapshotError("Snapshot name must be between 1 and 100 characters")
    running_item_count = snapshot.get("running_item_count", 0)
    if isinstance(running_item_count, bool) or not isinstance(running_item_count, int) or running_item_count < 0:
        raise SnapshotError("Snapshot running_item_count must be a non-negative integer")

    items = snapshot.get("items")
    if not isinstance(items, list):
        raise SnapshotError("Snapshot items must be an array")

    prohibited_keys = TRANSIENT_EXTRA_DATA_KEYS.union(sensitive_keys)
    orders = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise SnapshotError(f"Snapshot item {index} must be an object")
        order = item.get("order")
        if isinstance(order, bool) or not isinstance(order, int) or order < 0:
            raise SnapshotError(f"Snapshot item {index} has an invalid order")
        orders.append(order)
        if not isinstance(item.get("original_prompt_id"), str):
            raise SnapshotError(f"Snapshot item {index} has an invalid original_prompt_id")
        if not isinstance(item.get("prompt"), dict):
            raise SnapshotError(f"Snapshot item {index} prompt must be an object")
        extra_data = item.get("extra_data")
        if not isinstance(extra_data, dict):
            raise SnapshotError(f"Snapshot item {index} extra_data must be an object")
        found_prohibited = prohibited_keys.intersection(extra_data)
        if found_prohibited:
            names = ", ".join(sorted(found_prohibited))
            raise SnapshotError(f"Snapshot item {index} contains transient or sensitive extra_data: {names}")
        targets = item.get("partial_execution_targets")
        if targets is not None and not isinstance(targets, list):
            raise SnapshotError(f"Snapshot item {index} partial_execution_targets must be an array or null")

    if sorted(orders) != list(range(len(items))):
        raise SnapshotError("Snapshot item order values must be unique and contiguous from zero")
    if running_item_count > len(items):
        raise SnapshotError("Snapshot running_item_count cannot exceed its item count")
    return snapshot


def serialize_snapshot(snapshot, sensitive_keys=()):
    validate_snapshot(snapshot, sensitive_keys=sensitive_keys)
    try:
        data = json.dumps(snapshot, indent=2, ensure_ascii=False).encode("utf-8")
        validate_snapshot(json.loads(data), sensitive_keys=sensitive_keys)
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise SnapshotError(f"Snapshot cannot be written as JSON: {error}") from error
    return data


def parse_snapshot(data, sensitive_keys=()):
    try:
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        snapshot = json.loads(data) if isinstance(data, str) else data
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SnapshotError(f"Invalid snapshot JSON: {error}") from error
    return validate_snapshot(snapshot, sensitive_keys=sensitive_keys)


def _queue_id(name, created_at):
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-_")[:60]
    if not slug:
        slug = "queue"
    timestamp = created_at.replace("-", "").replace(":", "").replace(".", "")
    return f"{timestamp}-{slug}.json"


def _queue_path(queue_directory, queue_id):
    if not isinstance(queue_id, str) or QUEUE_ID_PATTERN.fullmatch(queue_id) is None:
        raise SnapshotError("Invalid saved queue id")
    return Path(queue_directory) / queue_id


def write_snapshot(queue_directory, snapshot, name, sensitive_keys=()):
    if not isinstance(name, str) or not name.strip():
        raise SnapshotError("Queue name is required")
    if len(name.strip()) > 100:
        raise SnapshotError("Queue name must be 100 characters or fewer")

    snapshot = copy.deepcopy(snapshot)
    snapshot["name"] = name.strip()
    data = serialize_snapshot(snapshot, sensitive_keys=sensitive_keys)
    temp_path = None
    try:
        queue_directory = Path(queue_directory)
        queue_directory.mkdir(parents=True, exist_ok=True)
        queue_id = _queue_id(snapshot["name"], snapshot["created_at"])
        path = _queue_path(queue_directory, queue_id)
        with tempfile.NamedTemporaryFile(dir=queue_directory, prefix=".queue-", suffix=".tmp", delete=False) as temp_file:
            temp_path = Path(temp_file.name)
            temp_file.write(data)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_path, path)
    except OSError as error:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise SnapshotError(f"Could not save queue: {error}") from error
    return queue_id, snapshot


def read_saved_queue(queue_directory, queue_id, sensitive_keys=()):
    path = _queue_path(queue_directory, queue_id)
    try:
        return parse_snapshot(path.read_bytes(), sensitive_keys=sensitive_keys)
    except FileNotFoundError as error:
        raise SnapshotError("Saved queue not found") from error
    except OSError as error:
        raise SnapshotError(f"Could not read saved queue: {error}") from error


def _workflow_files_by_id(workflow_directory):
    workflow_directory = Path(workflow_directory)
    if not workflow_directory.exists():
        return {}

    workflows = {}
    for path in workflow_directory.rglob("*.json"):
        try:
            workflow = json.loads(path.read_bytes())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        workflow_id = workflow.get("id") if isinstance(workflow, dict) else None
        if isinstance(workflow_id, str):
            workflows.setdefault(workflow_id, []).append(path.relative_to(workflow_directory).as_posix())
    return workflows


def _snapshot_workflow_files(snapshot, workflows):
    workflow_ids = []
    for item in snapshot["items"]:
        extra_pnginfo = item["extra_data"].get("extra_pnginfo", {})
        workflow = extra_pnginfo.get("workflow", {}) if isinstance(extra_pnginfo, dict) else {}
        workflow_id = workflow.get("id") if isinstance(workflow, dict) else None
        if isinstance(workflow_id, str) and workflow_id not in workflow_ids:
            workflow_ids.append(workflow_id)
    return sorted({path for workflow_id in workflow_ids for path in workflows.get(workflow_id, ())})


def list_saved_queues(queue_directory, sensitive_keys=(), workflow_directory=None):
    queue_directory = Path(queue_directory)
    if not queue_directory.exists():
        return []

    workflows = _workflow_files_by_id(workflow_directory) if workflow_directory is not None else {}
    queues = []
    for path in queue_directory.glob("*.json"):
        if QUEUE_ID_PATTERN.fullmatch(path.name) is None:
            continue
        try:
            snapshot = parse_snapshot(path.read_bytes(), sensitive_keys=sensitive_keys)
            stat = path.stat()
        except (OSError, SnapshotError):
            continue
        queues.append({
            "id": path.name,
            "name": snapshot.get("name") or path.stem,
            "created_at": snapshot["created_at"],
            "item_count": len(snapshot["items"]),
            "running_item_count": snapshot.get("running_item_count", 0),
            "size": stat.st_size,
            "workflow_files": _snapshot_workflow_files(snapshot, workflows),
        })
    queues.sort(key=lambda queue: queue["created_at"], reverse=True)
    return queues


def delete_saved_queue(queue_directory, queue_id):
    path = _queue_path(queue_directory, queue_id)
    try:
        path.unlink()
    except FileNotFoundError as error:
        raise SnapshotError("Saved queue not found") from error
    except OSError as error:
        raise SnapshotError(f"Could not delete saved queue: {error}") from error


def open_queue_directory(queue_directory):
    path = Path(queue_directory)
    try:
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(("open", str(path)))
        else:
            subprocess.Popen(("xdg-open", str(path)))
    except OSError as error:
        raise SnapshotError(f"Could not open queue folder: {error}") from error


def save_queue(prompt_queue, queue_directory, name, sensitive_keys=()):
    with prompt_queue.mutex:
        pending = copy.deepcopy(prompt_queue.queue)
        snapshot = build_snapshot(pending, sensitive_keys=sensitive_keys)
        return write_snapshot(queue_directory, snapshot, name, sensitive_keys=sensitive_keys)


def save_and_stop_queue(prompt_queue, queue_directory, name, sensitive_keys=(), writer=write_snapshot, interrupt=None):
    with prompt_queue.mutex:
        pending = copy.deepcopy(prompt_queue.queue)
        running = copy.deepcopy(list(prompt_queue.currently_running.values()))
        snapshot = build_snapshot(pending, running=running, sensitive_keys=sensitive_keys)
        result = writer(queue_directory, snapshot, name, sensitive_keys=sensitive_keys)

        prompt_queue.queue = []
        prompt_queue.server.queue_updated()
        if running and interrupt is not None:
            interrupt()
        return result
