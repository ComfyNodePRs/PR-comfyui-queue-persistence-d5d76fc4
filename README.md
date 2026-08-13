# ComfyUI Queue Persistence

Adds a **QM** toolbar button that opens a queue management popup. This is a frontend/backend extension and does not add executable nodes.

- **Save queue** stores pending jobs without changing the active queue.
- **Stop now & save** stores the running and pending jobs, clears pending work, and interrupts the current job. The interrupted job restarts from the beginning when loaded.
- Saved queues can be loaded in append or replace mode, or deleted from the popup.
- Every restored item is submitted through ComfyUI's `/prompt` API and receives a new prompt ID; invalid items are reported individually.

Snapshots are JSON files in the current ComfyUI user's `queues` folder (normally `user/default/queues`). They preserve validated execution targets and workflow metadata in `extra_data`, but omit transient client/timestamp data and the queue's sensitive tuple field. No browser downloads or uploads are used.

This is queue persistence, not execution or sampler checkpointing. Restored jobs start from the beginning.
