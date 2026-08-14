export const SNAPSHOT_FORMAT = "comfyui-queue-snapshot";
export const SNAPSHOT_VERSION = 1;

const PROHIBITED_EXTRA_DATA = new Set([
	"client_id",
	"create_time",
	"auth_token_comfy_org",
	"api_key_comfy_org",
]);

export function validateSnapshot(snapshot) {
	if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot)) {
		throw new Error("Snapshot root must be an object");
	}
	if (snapshot.format !== SNAPSHOT_FORMAT) throw new Error("Not a ComfyUI queue snapshot");
	if (snapshot.version !== SNAPSHOT_VERSION) {
		throw new Error(`Unsupported queue snapshot version: ${String(snapshot.version)}`);
	}
	if (typeof snapshot.created_at !== "string") throw new Error("Snapshot created_at must be a string");
	if (!Array.isArray(snapshot.items)) throw new Error("Snapshot items must be an array");

	const orders = [];
	for (const [index, item] of snapshot.items.entries()) {
		if (!item || typeof item !== "object" || Array.isArray(item)) throw new Error(`Snapshot item ${index} must be an object`);
		if (!Number.isInteger(item.order) || item.order < 0) throw new Error(`Snapshot item ${index} has an invalid order`);
		orders.push(item.order);
		if (typeof item.original_prompt_id !== "string") throw new Error(`Snapshot item ${index} has an invalid original_prompt_id`);
		if (!item.prompt || typeof item.prompt !== "object" || Array.isArray(item.prompt)) throw new Error(`Snapshot item ${index} prompt must be an object`);
		if (!item.extra_data || typeof item.extra_data !== "object" || Array.isArray(item.extra_data)) throw new Error(`Snapshot item ${index} extra_data must be an object`);
		for (const key of PROHIBITED_EXTRA_DATA) {
			if (Object.hasOwn(item.extra_data, key)) throw new Error(`Snapshot item ${index} contains transient or sensitive extra_data: ${key}`);
		}
		if (item.partial_execution_targets !== null && !Array.isArray(item.partial_execution_targets)) {
			throw new Error(`Snapshot item ${index} partial_execution_targets must be an array or null`);
		}
	}
	orders.sort((a, b) => a - b);
	if (orders.some((order, index) => order !== index)) {
		throw new Error("Snapshot item order values must be unique and contiguous from zero");
	}
	return snapshot;
}

export function createPromptBody(item, clientId) {
	const body = {
		client_id: clientId,
		prompt: item.prompt,
		extra_data: item.extra_data,
	};
	if (item.partial_execution_targets !== null) {
		body.partial_execution_targets = item.partial_execution_targets;
	}
	return body;
}

async function responseError(response) {
	let data;
	try {
		data = await response.json();
	} catch {
		return `${response.status} ${response.statusText}`.trim();
	}
	const error = data.error || data;
	const parts = [error.message || error.type || error.error || `HTTP ${response.status}`];
	if (error.details) parts.push(error.details);
	if (data.node_errors && Object.keys(data.node_errors).length) parts.push(JSON.stringify(data.node_errors));
	return parts.join(": ");
}

export async function importSnapshot(snapshot, mode, fetchApi, clientId) {
	validateSnapshot(snapshot);
	if (mode !== "append" && mode !== "replace") throw new Error(`Unknown import mode: ${mode}`);

	if (mode === "replace") {
		const clearResponse = await fetchApi("/queue", {
			method: "POST",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify({ clear: true }),
		});
		if (!clearResponse.ok) throw new Error(`Could not clear the pending queue: ${await responseError(clearResponse)}`);
	}

	const queued = [];
	const failures = [];
	const items = [...snapshot.items].sort((a, b) => a.order - b.order);
	for (const item of items) {
		try {
			const response = await fetchApi("/prompt", {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify(createPromptBody(item, clientId)),
			});
			if (!response.ok) {
				failures.push({ order: item.order, original_prompt_id: item.original_prompt_id, error: await responseError(response) });
				continue;
			}
			const result = await response.json();
			queued.push({ order: item.order, original_prompt_id: item.original_prompt_id, prompt_id: result.prompt_id });
		} catch (error) {
			failures.push({ order: item.order, original_prompt_id: item.original_prompt_id, error: error.message || String(error) });
		}
	}
	return { total: items.length, queued, failures };
}
