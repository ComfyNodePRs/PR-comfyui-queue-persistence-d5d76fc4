# ComfyUI Queue Persistence

Adds **Export Queue**, **Save & Stop Queue**, and **Import Queue** commands under the **Queue Persistence** menu. This is a frontend/backend extension and does not add executable nodes.

- Export downloads all pending API prompts in their execution order.
- Save & Stop downloads the same snapshot and atomically removes those pending prompts. The current prompt keeps running.
- Import supports append and replace modes. Every item is submitted through ComfyUI's `/prompt` API and receives a new prompt ID; invalid items are reported individually.

Snapshots preserve the validated execution targets and workflow metadata in `extra_data`, but omit transient client/timestamp data and the queue's sensitive tuple field.

This is queue persistence, not execution or sampler checkpointing. Restored jobs start from the beginning.
