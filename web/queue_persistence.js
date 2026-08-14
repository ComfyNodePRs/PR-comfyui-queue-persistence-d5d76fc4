const { app } = window.comfyAPI.app;
const { api } = window.comfyAPI.api;
const { ComfyButton } = window.comfyAPI.button;
const { ComfyButtonGroup } = window.comfyAPI.buttonGroup;

import { importSnapshot } from "./snapshot.js";


const ROUTE_PREFIX = "/queue-persistence";
const stylesheet = document.createElement("link");
stylesheet.rel = "stylesheet";
stylesheet.href = new URL("./queue_persistence.css", import.meta.url).href;
document.head.append(stylesheet);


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

async function fetchJson(path, options) {
	const response = await api.fetchApi(path, options);
	if (!response.ok) throw new Error(await errorMessage(response));
	return response.status === 204 ? null : response.json();
}

function queueName() {
	return `Queue ${new Intl.DateTimeFormat(undefined, {
		month: "short",
		day: "numeric",
		hour: "2-digit",
		minute: "2-digit",
	}).format(new Date())}`;
}

function plural(count, word) {
	return `${count} ${word}${count === 1 ? "" : "s"}`;
}

function formatSize(bytes) {
	if (bytes < 1024) return `${bytes} B`;
	if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
	return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function element(tag, className, text) {
	const node = document.createElement(tag);
	if (className) node.className = className;
	if (text !== undefined) node.textContent = text;
	return node;
}

class QueueManagerDialog {
	constructor() {
		this.overlay = element("div", "qm-overlay");
		this.overlay.hidden = true;
		this.dialog = element("section", "qm-dialog");
		this.dialog.setAttribute("role", "dialog");
		this.dialog.setAttribute("aria-modal", "true");
		this.dialog.setAttribute("aria-labelledby", "qm-title");
		this.overlay.append(this.dialog);

		const header = element("header", "qm-header");
		const heading = element("div");
		const title = element("h2", "qm-title", "Queue Manager");
		title.id = "qm-title";
		heading.append(title, element("p", "qm-subtitle", "Save work for later or restore a saved queue."));
		const close = element("button", "qm-icon-button", "×");
		close.type = "button";
		close.title = "Close";
		close.setAttribute("aria-label", "Close queue manager");
		close.addEventListener("click", () => this.close());
		header.append(heading, close);

		const savePanel = element("div", "qm-save-panel");
		const saveLabel = element("label", "qm-save-label", "Queue name");
		this.nameInput = element("input", "qm-name-input");
		this.nameInput.type = "text";
		this.nameInput.maxLength = 100;
		this.nameInput.placeholder = "Queue name";
		saveLabel.append(this.nameInput);
		const saveActions = element("div", "qm-save-actions");
		this.saveButton = this.actionButton("Save queue", "qm-button qm-primary", () => this.save(false));
		this.stopSaveButton = this.actionButton("Stop now & save", "qm-button qm-danger", () => this.save(true));
		this.stopSaveButton.title = "Save the running and pending jobs, clear pending jobs, and interrupt the current job";
		saveActions.append(this.saveButton, this.stopSaveButton);
		savePanel.append(saveLabel, saveActions);

		const listHeader = element("div", "qm-list-header");
		listHeader.append(element("h3", "", "Saved queues"));
		const listActions = element("div", "qm-list-actions");
		const modeToggle = element("label", "qm-mode-toggle");
		this.replaceToggle = element("input");
		this.replaceToggle.type = "checkbox";
		this.replaceToggle.checked = true;
		this.modeLabel = element("span", "qm-mode-label");
		this.replaceToggle.addEventListener("change", () => this.updateLoadMode());
		modeToggle.append(this.replaceToggle, element("span", "qm-switch"), this.modeLabel);
		this.updateLoadMode();
		const folder = this.actionButton("Folder", "qm-button qm-secondary qm-compact", () => this.openFolder());
		const refresh = this.actionButton("Refresh", "qm-button qm-secondary qm-compact", () => this.refreshAll());
		listActions.append(folder, modeToggle, refresh);
		listHeader.append(listActions);
		this.list = element("div", "qm-list");

		this.dialog.append(header, savePanel, listHeader, this.list);
		document.body.append(this.overlay);
		this.busy = false;
		this.pendingCount = null;
		this.runningCount = null;
		this.updateSaveButtons();
		this.overlay.addEventListener("mousedown", (event) => {
			if (event.target === this.overlay) this.close();
		});
		document.addEventListener("keydown", (event) => {
			if (event.key === "Escape" && !this.overlay.hidden) this.close();
		});
		api.addEventListener("status", () => {
			if (!this.overlay.hidden && !this.busy) this.refreshQueueState();
		});
	}

	actionButton(label, className, action) {
		const button = element("button", className, label);
		button.type = "button";
		button.addEventListener("click", action);
		return button;
	}

	updateLoadMode() {
		const replace = this.replaceToggle.checked;
		this.modeLabel.textContent = replace ? "Replace queue" : "Append queue";
		this.replaceToggle.setAttribute("aria-label", replace ? "Replace queue when loading" : "Append queue when loading");
	}

	async openFolder() {
		this.setBusy(true);
		try {
			await fetchJson(`${ROUTE_PREFIX}/open-folder`, { method: "POST" });
			notify("Queue folder opened");
		} catch (error) {
			notify("Could not open queue folder", error.message || String(error), "error");
		} finally {
			this.setBusy(false);
		}
	}

	async open() {
		this.nameInput.value = queueName();
		this.overlay.hidden = false;
		document.body.classList.add("qm-open");
		await this.refreshAll();
		this.nameInput.focus();
		this.nameInput.select();
	}

	close() {
		this.overlay.hidden = true;
		document.body.classList.remove("qm-open");
	}

	setBusy(busy) {
		this.busy = busy;
		this.dialog.classList.toggle("qm-busy", busy);
		for (const control of this.dialog.querySelectorAll("button, input")) control.disabled = busy;
		if (!busy) this.updateSaveButtons();
	}

	updateSaveButtons() {
		const stateKnown = this.pendingCount !== null && this.runningCount !== null;
		const noPendingJobs = stateKnown && this.pendingCount === 0;
		const queueEmpty = noPendingJobs && this.runningCount === 0;
		this.saveButton.disabled = this.busy || noPendingJobs;
		this.stopSaveButton.disabled = this.busy || queueEmpty;
		this.saveButton.title = noPendingJobs ? "No pending jobs to save" : "Save pending jobs";
		this.stopSaveButton.title = queueEmpty ? "The queue is empty" : "Save the running and pending jobs, clear pending jobs, and interrupt the current job";
	}

	async refreshQueueState() {
		try {
			const queue = await fetchJson("/queue");
			this.pendingCount = queue.queue_pending.length;
			this.runningCount = queue.queue_running.length;
		} catch {
			this.pendingCount = null;
			this.runningCount = null;
		}
		this.updateSaveButtons();
	}

	async refreshAll() {
		await Promise.all([this.refresh(), this.refreshQueueState()]);
	}

	async save(stopNow) {
		const name = this.nameInput.value.trim();
		if (!name) {
			this.nameInput.focus();
			notify("Queue name required", "Enter a name before saving.", "warn");
			return;
		}
		this.setBusy(true);
		try {
			const path = stopNow ? `${ROUTE_PREFIX}/save-stop` : `${ROUTE_PREFIX}/queues`;
			const result = await fetchJson(path, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ name }),
			});
			const count = result.queue.item_count;
			notify(stopNow ? "Queue stopped and saved" : "Queue saved", `${plural(count, "job")} saved in ComfyUI`);
			this.nameInput.value = queueName();
			await this.refreshAll();
		} catch (error) {
			notify(stopNow ? "Stop and save failed" : "Queue save failed", error.message || String(error), "error", 8000);
		} finally {
			this.setBusy(false);
		}
	}

	async load(queue, mode) {
		this.setBusy(true);
		try {
			const snapshot = await fetchJson(`${ROUTE_PREFIX}/queues/${encodeURIComponent(queue.id)}`);
			const result = await importSnapshot(snapshot, mode, api.fetchApi.bind(api), api.clientId ?? "");
			let deleteError;
			try {
				await fetchJson(`${ROUTE_PREFIX}/queues/${encodeURIComponent(queue.id)}`, { method: "DELETE" });
			} catch (error) {
				deleteError = error;
			}
			const summary = `${plural(result.queued.length, "job")} loaded; ${plural(result.failures.length, "job")} failed`;
			const detail = deleteError ? `${summary}. Saved queue could not be deleted: ${deleteError.message || String(deleteError)}` : summary;
			notify("Queue load finished", detail, result.failures.length || deleteError ? "warn" : "info", 8000);
			if (result.failures.length) {
				const details = result.failures.map((failure) => `#${failure.order + 1}: ${failure.error}`).join("\n");
				window.alert(`${summary}\n\n${details}`);
			}
			await this.refresh();
		} catch (error) {
			notify("Queue load failed", error.message || String(error), "error", 8000);
		} finally {
			await this.refreshQueueState();
			this.setBusy(false);
		}
	}

	async delete(queue) {
		this.setBusy(true);
		try {
			await fetchJson(`${ROUTE_PREFIX}/queues/${encodeURIComponent(queue.id)}`, { method: "DELETE" });
			notify("Saved queue deleted", queue.name);
			await this.refresh();
		} catch (error) {
			notify("Delete failed", error.message || String(error), "error");
		} finally {
			this.setBusy(false);
		}
	}

	deleteButton(queue) {
		let armed = false;
		let resetTimer;
		const button = this.actionButton("Delete", "qm-button qm-delete qm-compact", async () => {
			if (!armed) {
				armed = true;
				button.textContent = "Confirm deletion";
				button.classList.add("qm-delete-confirm");
				button.setAttribute("aria-label", `Confirm deletion of ${queue.name}`);
				resetTimer = window.setTimeout(reset, 4000);
				return;
			}

			window.clearTimeout(resetTimer);
			await this.delete(queue);
			if (button.isConnected) reset();
		});
		const reset = () => {
			armed = false;
			button.textContent = "Delete";
			button.classList.remove("qm-delete-confirm");
			button.setAttribute("aria-label", `Delete ${queue.name}`);
		};
		reset();
		return button;
	}

	renderQueue(queue) {
		const card = element("article", "qm-card");
		const info = element("div", "qm-card-info");
		info.append(element("h4", "qm-card-name", queue.name));
		const created = new Date(queue.created_at);
		const metadata = [
			plural(queue.item_count, "job"),
			created.toLocaleString(),
			formatSize(queue.size),
		];
		info.append(element("div", "qm-card-meta", metadata.join("  ·  ")));
		if (queue.running_item_count) {
			info.append(element("div", "qm-card-note", `${plural(queue.running_item_count, "interrupted job")} will restart from the beginning.`));
		}
		if (queue.workflow_files?.length) {
			const label = queue.workflow_files.length === 1 ? "Workflow" : "Workflows";
			const workflow = element("div", "qm-card-workflow", `${label}: ${queue.workflow_files.join(", ")}`);
			workflow.title = queue.workflow_files.join("\n");
			info.append(workflow);
		}

		const actions = element("div", "qm-card-actions");
		actions.append(
			this.actionButton("Load", "qm-button qm-primary qm-compact", () => this.load(queue, this.replaceToggle.checked ? "replace" : "append")),
			this.deleteButton(queue),
		);
		card.append(info, actions);
		return card;
	}

	async refresh() {
		this.list.replaceChildren(element("div", "qm-status", "Loading saved queues…"));
		try {
			const result = await fetchJson(`${ROUTE_PREFIX}/queues`);
			if (!result.queues.length) {
				const empty = element("div", "qm-empty");
				empty.append(element("div", "qm-empty-icon", "QM"), element("strong", "", "No saved queues yet"), element("span", "", "Name the current queue and save it above."));
				this.list.replaceChildren(empty);
				return;
			}
			this.list.replaceChildren(...result.queues.map((queue) => this.renderQueue(queue)));
		} catch (error) {
			this.list.replaceChildren(element("div", "qm-status qm-error", error.message || String(error)));
		}
	}
}


let dialog;
function openQueueManager() {
	if (!dialog) dialog = new QueueManagerDialog();
	return dialog.open();
}

app.registerExtension({
	name: "Comfy.QueuePersistence",
	commands: [
		{ id: "Comfy.QueuePersistence.Open", label: "Open Queue Manager", function: openQueueManager },
	],
	menuCommands: [
		{
			path: ["Queue Persistence"],
			commands: ["Comfy.QueuePersistence.Open"],
		},
	],
	setup() {
		const button = new ComfyButton({
			action: openQueueManager,
			tooltip: "Manage saved queues",
			content: "QM",
			classList: "comfyui-button comfyui-menu-mobile-collapse",
		});
		const group = new ComfyButtonGroup(button.element);
		app.menu?.settingsGroup.element.before(group.element);
	},
});
