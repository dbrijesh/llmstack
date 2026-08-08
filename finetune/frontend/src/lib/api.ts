// Mirrors finetune/app/schemas.py exactly -- keep in sync by hand, same as
// schemas.py itself mirrors app/training/train.py's DEFAULTS/MAX_LORA_RANK.
export const MAX_LORA_RANK = 64;

export interface Hyperparameters {
  lora_r: number;
  lora_alpha: number;
  lora_dropout: number;
  target_modules: string[];
  learning_rate: number;
  lr_scheduler_type: string;
  num_train_epochs: number;
  per_device_train_batch_size: number;
  gradient_accumulation_steps: number;
  max_seq_length: number;
  optim: string;
  bf16: boolean;
  gradient_checkpointing: boolean;
  warmup_ratio: number;
  logging_steps: number;
  save_steps: number;
  eval_steps: number;
  seed: number;
}

export const DEFAULT_HYPERPARAMETERS: Hyperparameters = {
  lora_r: 16,
  lora_alpha: 32,
  lora_dropout: 0.05,
  target_modules: ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
  learning_rate: 2e-4,
  lr_scheduler_type: "cosine",
  num_train_epochs: 3,
  per_device_train_batch_size: 4,
  gradient_accumulation_steps: 4,
  max_seq_length: 2048,
  optim: "paged_adamw_8bit",
  bf16: true,
  gradient_checkpointing: true,
  warmup_ratio: 0.03,
  logging_steps: 1,
  save_steps: 50,
  eval_steps: 50,
  seed: 42,
};

export interface DatasetRef {
  source: "upload" | "hf";
  ref: string;
  split?: string;
}

export interface RunCreateRequest {
  name: string;
  hf_token?: string | null;
  train_dataset: DatasetRef;
  val_dataset?: DatasetRef | null;
  hyperparameters: Hyperparameters;
}

export type RunStatus =
  | "queued"
  | "pausing_inference"
  | "training"
  | "resuming_inference"
  | "deploying"
  | "succeeded"
  | "succeeded_deploy_failed"
  | "failed"
  | "cancelled";

export const TERMINAL_STATUSES: RunStatus[] = [
  "succeeded",
  "succeeded_deploy_failed",
  "failed",
  "cancelled",
];

export interface RunResponse {
  id: string;
  name: string;
  status: RunStatus;
  base_model_id: string;
  train_dataset_source: string;
  train_dataset_ref: string;
  val_dataset_source: string | null;
  val_dataset_ref: string | null;
  output_dir: string | null;
  error_message: string | null;
  deployed_model_name: string | null;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
}

export interface DatasetUploadResponse {
  upload_id: string;
  num_examples: number;
}

class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = await resp.json();
      detail = body.detail || detail;
    } catch {
      // response body wasn't JSON -- fall back to statusText
    }
    throw new ApiError(resp.status, detail);
  }
  if (resp.status === 204) return undefined as T;
  return resp.json() as Promise<T>;
}

const BASE = "/finetune/api";

export const api = {
  listRuns: () => request<RunResponse[]>(`${BASE}/runs`),
  getRun: (id: string) => request<RunResponse>(`${BASE}/runs/${id}`),
  createRun: (body: RunCreateRequest) =>
    request<RunResponse>(`${BASE}/runs`, { method: "POST", body: JSON.stringify(body) }),
  cancelRun: (id: string) => request<{ status: string }>(`${BASE}/runs/${id}/cancel`, { method: "POST" }),
  redeployRun: (id: string) => request<RunResponse>(`${BASE}/runs/${id}/redeploy`, { method: "POST" }),
  uploadDataset: async (file: File): Promise<DatasetUploadResponse> => {
    const form = new FormData();
    form.append("file", file);
    const resp = await fetch(`${BASE}/datasets/upload`, { method: "POST", body: form });
    if (!resp.ok) {
      let detail = resp.statusText;
      try {
        const body = await resp.json();
        detail = body.detail || detail;
      } catch {
        // ignore
      }
      throw new ApiError(resp.status, detail);
    }
    return resp.json();
  },
};

export function streamUrl(runId: string): string {
  return `${BASE}/runs/${runId}/stream`;
}
