import json
import importlib.util
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

MODULE_PATH = Path(__file__).parents[1] / "snapshot.py"
SPEC = importlib.util.spec_from_file_location("queue_persistence_snapshot", MODULE_PATH)
SNAPSHOT_MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = SNAPSHOT_MODULE
SPEC.loader.exec_module(SNAPSHOT_MODULE)

SnapshotError = SNAPSHOT_MODULE.SnapshotError
build_snapshot = SNAPSHOT_MODULE.build_snapshot
delete_saved_queue = SNAPSHOT_MODULE.delete_saved_queue
list_saved_queues = SNAPSHOT_MODULE.list_saved_queues
open_queue_directory = SNAPSHOT_MODULE.open_queue_directory
parse_snapshot = SNAPSHOT_MODULE.parse_snapshot
read_saved_queue = SNAPSHOT_MODULE.read_saved_queue
save_and_stop_queue = SNAPSHOT_MODULE.save_and_stop_queue
save_queue = SNAPSHOT_MODULE.save_queue
serialize_snapshot = SNAPSHOT_MODULE.serialize_snapshot


SENSITIVE_KEYS = ("auth_token_comfy_org", "api_key_comfy_org")


class FakeServer:
    def __init__(self):
        self.updates = 0

    def queue_updated(self):
        self.updates += 1


class FakeQueue:
    def __init__(self, pending=(), running=()):
        self.mutex = threading.RLock()
        self.queue = list(pending)
        self.currently_running = dict(enumerate(running))
        self.server = FakeServer()


def queue_item(number, prompt_id, marker, extra_data=None, targets=None, sensitive=None):
    return (
        number,
        prompt_id,
        {"1": {"class_type": marker, "inputs": {}}},
        extra_data or {},
        ["1"] if targets is None else targets,
        sensitive or {},
    )


class SnapshotTests(unittest.TestCase):
    def test_execution_order_is_preserved_from_heap_priority(self):
        pending = [
            queue_item(30, "third", "Third"),
            queue_item(10, "first", "First"),
            queue_item(20, "second", "Second"),
        ]

        restored = parse_snapshot(serialize_snapshot(build_snapshot(pending)))

        self.assertEqual([item["original_prompt_id"] for item in restored["items"]], ["first", "second", "third"])
        self.assertEqual([item["prompt"]["1"]["class_type"] for item in restored["items"]], ["First", "Second", "Third"])

    def test_stop_save_captures_running_and_pending_then_interrupts(self):
        running = queue_item(1, "running", "Running")
        queue = FakeQueue([queue_item(2, "pending", "Pending")], [running])
        interrupted = []

        with tempfile.TemporaryDirectory() as directory:
            _, snapshot = save_and_stop_queue(queue, directory, "Work", interrupt=lambda: interrupted.append(True))

        self.assertEqual([item["original_prompt_id"] for item in snapshot["items"]], ["running", "pending"])
        self.assertEqual(snapshot["running_item_count"], 1)
        self.assertEqual(queue.currently_running, {0: running})
        self.assertEqual(queue.queue, [])
        self.assertEqual(interrupted, [True])

    def test_no_pending_job_can_be_popped_during_save_stop(self):
        queue = FakeQueue([queue_item(2, "pending", "Pending")])
        serializer_entered = threading.Event()
        allow_serializer_to_finish = threading.Event()
        worker_started = threading.Event()
        popped = []

        def blocking_writer(directory, snapshot, name, sensitive_keys=()):
            serializer_entered.set()
            if not allow_serializer_to_finish.wait(timeout=2):
                raise AssertionError("serializer timed out")
            return "saved.json", snapshot

        def save():
            save_and_stop_queue(queue, "ignored", "Work", writer=blocking_writer)

        def worker():
            worker_started.set()
            with queue.mutex:
                if queue.queue:
                    popped.append(queue.queue.pop(0))

        saver = threading.Thread(target=save)
        saver.start()
        self.assertTrue(serializer_entered.wait(timeout=2))
        executor = threading.Thread(target=worker)
        executor.start()
        self.assertTrue(worker_started.wait(timeout=2))
        self.assertTrue(executor.is_alive())

        allow_serializer_to_finish.set()
        saver.join(timeout=2)
        executor.join(timeout=2)

        self.assertFalse(saver.is_alive())
        self.assertFalse(executor.is_alive())
        self.assertEqual(popped, [])

    def test_failed_snapshot_write_leaves_queue_untouched(self):
        pending = [queue_item(2, "pending", "Pending")]
        queue = FakeQueue(pending)

        def fail_write(directory, snapshot, name, sensitive_keys=()):
            raise SnapshotError("disk full")

        with self.assertRaisesRegex(SnapshotError, "disk full"):
            save_and_stop_queue(queue, "ignored", "Work", writer=fail_write)

        self.assertEqual(queue.queue, pending)
        self.assertEqual(queue.server.updates, 0)

    def test_saved_queue_is_written_listed_read_and_deleted(self):
        queue = FakeQueue([queue_item(2, "pending", "Pending")])

        with tempfile.TemporaryDirectory() as directory:
            queue_id, snapshot = save_queue(queue, directory, "Evening renders")
            listed = list_saved_queues(directory)
            restored = read_saved_queue(directory, queue_id)

            self.assertEqual(snapshot["name"], "Evening renders")
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["id"], queue_id)
            self.assertEqual(listed[0]["name"], "Evening renders")
            self.assertEqual(listed[0]["item_count"], 1)
            self.assertEqual(restored, snapshot)
            self.assertEqual(len(queue.queue), 1)

            delete_saved_queue(directory, queue_id)
            self.assertEqual(list_saved_queues(directory), [])

    def test_saved_queue_lists_matching_workflow_files(self):
        workflow_id = "workflow-id"
        queue = FakeQueue([queue_item(
            2,
            "pending",
            "Pending",
            extra_data={"extra_pnginfo": {"workflow": {"id": workflow_id}}},
        )])

        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as workflow_directory:
            workflow_path = Path(workflow_directory) / "video" / "example.json"
            workflow_path.parent.mkdir()
            workflow_path.write_text(json.dumps({"id": workflow_id}), encoding="utf-8")
            (Path(workflow_directory) / "other.json").write_text(json.dumps({"id": "other-id"}), encoding="utf-8")
            save_queue(queue, directory, "Work")

            listed = list_saved_queues(directory, workflow_directory=workflow_directory)

        self.assertEqual(listed[0]["workflow_files"], ["video/example.json"])

    def test_saved_queue_id_cannot_escape_queue_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(SnapshotError, "Invalid saved queue id"):
                read_saved_queue(directory, "../outside.json")

    def test_open_queue_directory_creates_and_opens_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            queue_directory = Path(directory) / "queues"
            with mock.patch.object(SNAPSHOT_MODULE.sys, "platform", "linux"), mock.patch.object(SNAPSHOT_MODULE.subprocess, "Popen") as popen:
                open_queue_directory(queue_directory)

            self.assertTrue(queue_directory.is_dir())
            popen.assert_called_once_with(("xdg-open", str(queue_directory)))

    def test_transient_and_sensitive_tuple_data_are_not_serialized(self):
        item = queue_item(
            1,
            "prompt-id",
            "Node",
            extra_data={
                "client_id": "client",
                "create_time": 1234,
                "extra_pnginfo": {"workflow": {"id": "workflow-id"}},
                "auth_token_comfy_org": "should-also-be-removed",
            },
            sensitive={"auth_token_comfy_org": "secret", "future_secret": "secret"},
        )

        snapshot = build_snapshot([item], sensitive_keys=SENSITIVE_KEYS)
        encoded = serialize_snapshot(snapshot, sensitive_keys=SENSITIVE_KEYS)
        extra_data = snapshot["items"][0]["extra_data"]

        self.assertEqual(extra_data, {"extra_pnginfo": {"workflow": {"id": "workflow-id"}}})
        self.assertNotIn(b"client_id", encoded)
        self.assertNotIn(b"create_time", encoded)
        self.assertNotIn(b"should-also-be-removed", encoded)
        self.assertNotIn(b"future_secret", encoded)
        self.assertNotIn(b"secret", encoded)

    def test_corrupt_or_unsupported_snapshot_is_rejected(self):
        cases = [
            ("not json", "Invalid snapshot JSON"),
            (json.dumps({"format": "other", "version": 1, "created_at": "now", "items": []}), "Not a ComfyUI queue snapshot"),
            (json.dumps({"format": "comfyui-queue-snapshot", "version": 2, "created_at": "now", "items": []}), "Unsupported queue snapshot version"),
        ]
        for document, message in cases:
            with self.subTest(document=document):
                with self.assertRaisesRegex(SnapshotError, message):
                    parse_snapshot(document)


if __name__ == "__main__":
    unittest.main()
