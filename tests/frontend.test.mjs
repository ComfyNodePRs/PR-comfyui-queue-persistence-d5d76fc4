import assert from "node:assert/strict";
import test from "node:test";

import { importSnapshot } from "../web/snapshot.js";


function item(order, originalPromptId, classType) {
	return {
		order,
		original_prompt_id: originalPromptId,
		prompt: { "1": { class_type: classType, inputs: {} } },
		extra_data: { extra_pnginfo: { workflow: { id: originalPromptId } } },
		partial_execution_targets: ["1"],
	};
}

function snapshot(items) {
	return {
		format: "comfyui-queue-snapshot",
		version: 1,
		created_at: "2026-01-01T00:00:00Z",
		items,
	};
}

function response(ok, data, status = ok ? 200 : 400) {
	return {
		ok,
		status,
		statusText: ok ? "OK" : "Bad Request",
		async json() { return data; },
	};
}

test("append restores in order through /prompt and receives new IDs", async () => {
	const calls = [];
	let nextId = 1;
	const fetchApi = async (path, options) => {
		calls.push({ path, body: JSON.parse(options.body) });
		return response(true, { prompt_id: `new-${nextId++}` });
	};

	const result = await importSnapshot(
		snapshot([item(1, "old-second", "Second"), item(0, "old-first", "First")]),
		"append",
		fetchApi,
		"current-client",
	);

	assert.deepEqual(calls.map((call) => call.path), ["/prompt", "/prompt"]);
	assert.deepEqual(calls.map((call) => call.body.prompt["1"].class_type), ["First", "Second"]);
	assert.ok(calls.every((call) => call.body.client_id === "current-client"));
	assert.ok(calls.every((call) => !("prompt_id" in call.body) && !("number" in call.body)));
	assert.deepEqual(result.queued.map((queued) => queued.prompt_id), ["new-1", "new-2"]);
	assert.ok(result.queued.every((queued) => queued.prompt_id !== queued.original_prompt_id));
});

test("replace clears pending before submitting snapshot items", async () => {
	const calls = [];
	const fetchApi = async (path, options) => {
		calls.push({ path, body: JSON.parse(options.body) });
		return response(true, path === "/prompt" ? { prompt_id: "new-id" } : {});
	};

	await importSnapshot(snapshot([item(0, "old-id", "Node")]), "replace", fetchApi);

	assert.deepEqual(calls.map((call) => call.path), ["/queue", "/prompt"]);
	assert.deepEqual(calls[0].body, { clear: true });
});

test("missing custom node or model validation is reported per item", async () => {
	let promptCall = 0;
	const fetchApi = async () => {
		promptCall += 1;
		if (promptCall === 1) return response(true, { prompt_id: "new-id" });
		return response(false, {
			error: {
				type: "invalid_prompt",
				message: "Cannot execute because node MissingNode does not exist",
				details: "Model missing-model.safetensors was not found",
			},
			node_errors: { "1": { errors: [{ message: "Missing model" }] } },
		});
	};

	const result = await importSnapshot(
		snapshot([item(0, "old-good", "GoodNode"), item(1, "old-bad", "MissingNode")]),
		"append",
		fetchApi,
	);

	assert.equal(result.queued.length, 1);
	assert.equal(result.failures.length, 1);
	assert.match(result.failures[0].error, /MissingNode/);
	assert.match(result.failures[0].error, /missing-model\.safetensors/);
	assert.match(result.failures[0].error, /Missing model/);
});
