const { app } = window.comfyAPI.app;
const { api } = window.comfyAPI.api;

import { importSnapshot, validateSnapshot } from "./snapshot.js";


function notify(summary, detail = "", severity = "info", life = 5000) {
	if (app.extensionManager?.toast) {
		app.extensionManager.toast.add({ severity, summary, detail, life });
	} else {
		window.alert(detail ? `${summary}\n\n${detail}` : summary);
	}
}

async function errorMessage(response) {
	try {
		const data = await response.json();
		return data.error?.message || data.error || `${response.status} ${response.statusText}`;
	} catch {
		return `${response.status} ${response.statusText}`;
	}
}

function downloadBlob(blob, filename) {
	const url = URL.createObjectURL(blob);
	const link = document.createElement("a");
	link.href = url;
	link.download = filename;
	document.body.appendChild(link);
	link.click();
	link.remove();
	URL.revokeObjectURL(url);
}

function responseFilename(response) {
	const disposition = response.headers.get("Content-Disposition") || "";
	const match = disposition.match(/filename="([^"]+)"/);
	return match?.[1] || `comfyui-queue-${new Date().toISOString().replaceAll(":", "-")}.json`;
}

async function downloadSnapshot(path, method) {
	const response = await api.fetchApi(path, { method });
	if (!response.ok) throw new Error(await errorMessage(response));
	const count = Number(response.headers.get("X-Queue-Persistence-Items") || 0);
	downloadBlob(await response.blob(), responseFilename(response));
	return count;
}

async function exportQueue() {
	try {
		const count = await downloadSnapshot("/queue-persistence/export", "GET");
		notify("Queue exported", `${count} pending job${count === 1 ? "" : "s"} saved`);
	} catch (error) {
		notify("Queue export failed", error.message || String(error), "error");
	}
}

async function saveAndStopQueue() {
	if (!window.confirm("Save every pending job and remove it from the queue? The currently running job will continue.")) return;
	try {
		const count = await downloadSnapshot("/queue-persistence/save-stop", "POST");
		notify("Queue saved and stopped", `${count} pending job${count === 1 ? "" : "s"} saved; the running job was not interrupted`);
	} catch (error) {
		notify("Save and stop failed", error.message || String(error), "error");
	}
}

function pickJsonFile() {
	return new Promise((resolve) => {
		const input = document.createElement("input");
		input.type = "file";
		input.accept = "application/json,.json";
		input.addEventListener("change", () => resolve(input.files?.[0] || null), { once: true });
		input.addEventListener("cancel", () => resolve(null), { once: true });
		input.click();
	});
}

async function importQueue() {
	try {
		const file = await pickJsonFile();
		if (!file) return;
		const text = await file.text();
		const snapshot = validateSnapshot(JSON.parse(text));

		const validation = await api.fetchApi("/queue-persistence/validate", {
			method: "POST",
			headers: { "Content-Type": "application/json" },
			body: text,
		});
		if (!validation.ok) throw new Error(await errorMessage(validation));

		const choice = window.prompt('Import mode: type "append" or "replace". Replace removes all pending jobs first.', "append");
		if (choice === null) return;
		const mode = choice.trim().toLowerCase();
		if (mode !== "append" && mode !== "replace") throw new Error('Import mode must be "append" or "replace"');

		const result = await importSnapshot(snapshot, mode, api.fetchApi.bind(api));
		const summary = `${result.total} jobs in snapshot; ${result.queued.length} queued successfully; ${result.failures.length} failed validation/import`;
		notify("Queue import finished", summary, result.failures.length ? "warn" : "info", 8000);
		if (result.failures.length) {
			const details = result.failures.map((failure) => `#${failure.order + 1} (${failure.original_prompt_id}): ${failure.error}`).join("\n");
			window.alert(`${summary}\n\n${details}`);
		}
	} catch (error) {
		notify("Queue import failed", error.message || String(error), "error", 8000);
	}
}

app.registerExtension({
	name: "Comfy.QueuePersistence",
	commands: [
		{ id: "Comfy.QueuePersistence.Export", label: "Export Queue", function: exportQueue },
		{ id: "Comfy.QueuePersistence.SaveStop", label: "Save & Stop Queue", function: saveAndStopQueue },
		{ id: "Comfy.QueuePersistence.Import", label: "Import Queue", function: importQueue },
	],
	menuCommands: [
		{
			path: ["Queue Persistence"],
			commands: [
				"Comfy.QueuePersistence.Export",
				"Comfy.QueuePersistence.SaveStop",
				"Comfy.QueuePersistence.Import",
			],
		},
	],
});
