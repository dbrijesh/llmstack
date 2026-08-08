import { FormEvent, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, DEFAULT_HYPERPARAMETERS, Hyperparameters, MAX_LORA_RANK, RunCreateRequest } from "../lib/api";

type DatasetTab = "upload" | "hf";

interface DatasetFieldState {
  tab: DatasetTab;
  uploadId: string | null;
  uploadFileName: string | null;
  uploading: boolean;
  hfId: string;
  hfSplit: string;
}

function emptyDataset(): DatasetFieldState {
  return { tab: "upload", uploadId: null, uploadFileName: null, uploading: false, hfId: "", hfSplit: "train" };
}

function DatasetField({
  label,
  state,
  onChange,
  optional,
}: {
  label: string;
  state: DatasetFieldState;
  onChange: (s: DatasetFieldState) => void;
  optional?: boolean;
}) {
  const handleUpload = async (file: File) => {
    onChange({ ...state, uploading: true, uploadFileName: file.name });
    try {
      const res = await api.uploadDataset(file);
      onChange({ ...state, uploading: false, uploadFileName: file.name, uploadId: res.upload_id });
    } catch (err) {
      onChange({ ...state, uploading: false, uploadFileName: null, uploadId: null });
      alert(`Upload failed: ${(err as Error).message}`);
    }
  };

  return (
    <div className="field">
      <label>
        {label} {optional && "(optional)"}
      </label>
      <div className="tabs">
        <button
          type="button"
          className={state.tab === "upload" ? "active" : ""}
          onClick={() => onChange({ ...state, tab: "upload" })}
        >
          Upload JSONL
        </button>
        <button
          type="button"
          className={state.tab === "hf" ? "active" : ""}
          onClick={() => onChange({ ...state, tab: "hf" })}
        >
          Hugging Face dataset
        </button>
      </div>

      {state.tab === "upload" ? (
        <div>
          <input
            type="file"
            accept=".jsonl,.json"
            onChange={(e) => e.target.files?.[0] && handleUpload(e.target.files[0])}
          />
          <div className="hint">
            {state.uploading && "Uploading…"}
            {!state.uploading && state.uploadId && `${state.uploadFileName} — ready`}
            {!state.uploading &&
              !state.uploadId &&
              'One JSON object per line: {"messages": [...]}, {"prompt","response"}, or {"instruction","output"}.'}
          </div>
        </div>
      ) : (
        <div className="field-row">
          <div>
            <input
              placeholder="e.g. tatsu-lab/alpaca"
              value={state.hfId}
              onChange={(e) => onChange({ ...state, hfId: e.target.value })}
            />
          </div>
          <div>
            <input
              placeholder="split (default: train)"
              value={state.hfSplit}
              onChange={(e) => onChange({ ...state, hfSplit: e.target.value })}
            />
          </div>
        </div>
      )}
    </div>
  );
}

export default function NewRunPage() {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [hfToken, setHfToken] = useState("");
  const [trainDs, setTrainDs] = useState<DatasetFieldState>(emptyDataset());
  const [wantVal, setWantVal] = useState(false);
  const [valDs, setValDs] = useState<DatasetFieldState>(emptyDataset());
  const [hp, setHp] = useState<Hyperparameters>(DEFAULT_HYPERPARAMETERS);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const setNum = (key: keyof Hyperparameters) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setHp((prev) => ({ ...prev, [key]: Number(e.target.value) }));

  const datasetRef = (s: DatasetFieldState) =>
    s.tab === "upload" ? { source: "upload" as const, ref: s.uploadId || "" } : { source: "hf" as const, ref: s.hfId, split: s.hfSplit || "train" };

  const datasetReady = (s: DatasetFieldState) => (s.tab === "upload" ? !!s.uploadId : s.hfId.trim().length > 0);

  const canSubmit = name.trim().length >= 2 && datasetReady(trainDs) && (!wantVal || datasetReady(valDs)) && !submitting;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSubmit) return;
    setSubmitting(true);
    setError(null);
    const body: RunCreateRequest = {
      name: name.trim().toLowerCase(),
      hf_token: hfToken.trim() || null,
      train_dataset: datasetRef(trainDs),
      val_dataset: wantVal ? datasetRef(valDs) : null,
      hyperparameters: hp,
    };
    try {
      const run = await api.createRun(body);
      navigate(`/runs/${run.id}`);
    } catch (err) {
      setError((err as Error).message);
      setSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit}>
      <div className="card">
        <h2>New fine-tuning run</h2>
        {error && <div className="error-banner">{error}</div>}

        <div className="field">
          <label>Run name</label>
          <input
            placeholder="e.g. support-tone-v1"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={48}
          />
          <div className="hint">Lowercase letters, digits, dashes. Becomes the deployed model id (ft-&lt;name&gt;).</div>
        </div>

        <div className="field">
          <label>Hugging Face token (optional)</label>
          <input
            type="password"
            placeholder="only needed for gated datasets/models"
            value={hfToken}
            onChange={(e) => setHfToken(e.target.value)}
            autoComplete="off"
          />
          <div className="hint">Never stored — passed straight through to the training process for this run only.</div>
        </div>

        <DatasetField label="Training dataset" state={trainDs} onChange={setTrainDs} />

        <div className="field">
          <label style={{ display: "flex", alignItems: "center", gap: 8, textTransform: "none" }}>
            <input
              type="checkbox"
              style={{ width: "auto" }}
              checked={wantVal}
              onChange={(e) => setWantVal(e.target.checked)}
            />
            Add a validation dataset
          </label>
        </div>
        {wantVal && <DatasetField label="Validation dataset" state={valDs} onChange={setValDs} optional />}
      </div>

      <div className="card">
        <h2>Hyperparameters</h2>
        <div className="field-row">
          <div className="field">
            <label>Epochs</label>
            <input type="number" step="0.5" min={0.5} max={50} value={hp.num_train_epochs} onChange={setNum("num_train_epochs")} />
          </div>
          <div className="field">
            <label>Learning rate</label>
            <input type="number" step="0.00001" value={hp.learning_rate} onChange={setNum("learning_rate")} />
          </div>
        </div>
        <div className="field-row">
          <div className="field">
            <label>LoRA rank (max {MAX_LORA_RANK})</label>
            <input type="number" min={1} max={MAX_LORA_RANK} value={hp.lora_r} onChange={setNum("lora_r")} />
          </div>
          <div className="field">
            <label>LoRA alpha</label>
            <input type="number" min={1} max={256} value={hp.lora_alpha} onChange={setNum("lora_alpha")} />
          </div>
        </div>

        <button type="button" className="advanced-toggle" onClick={() => setShowAdvanced((v) => !v)}>
          {showAdvanced ? "− Hide advanced settings" : "+ Show advanced settings"}
        </button>

        {showAdvanced && (
          <div style={{ marginTop: 16 }}>
            <div className="field-row">
              <div className="field">
                <label>LoRA dropout</label>
                <input type="number" step="0.01" min={0} max={0.5} value={hp.lora_dropout} onChange={setNum("lora_dropout")} />
              </div>
              <div className="field">
                <label>LR scheduler</label>
                <select value={hp.lr_scheduler_type} onChange={(e) => setHp((p) => ({ ...p, lr_scheduler_type: e.target.value }))}>
                  <option value="cosine">cosine</option>
                  <option value="linear">linear</option>
                  <option value="constant">constant</option>
                </select>
              </div>
            </div>
            <div className="field-row">
              <div className="field">
                <label>Batch size / device</label>
                <input
                  type="number"
                  min={1}
                  max={64}
                  value={hp.per_device_train_batch_size}
                  onChange={setNum("per_device_train_batch_size")}
                />
              </div>
              <div className="field">
                <label>Gradient accumulation steps</label>
                <input
                  type="number"
                  min={1}
                  max={128}
                  value={hp.gradient_accumulation_steps}
                  onChange={setNum("gradient_accumulation_steps")}
                />
              </div>
            </div>
            <div className="field-row">
              <div className="field">
                <label>Max sequence length</label>
                <input type="number" min={128} max={8192} value={hp.max_seq_length} onChange={setNum("max_seq_length")} />
              </div>
              <div className="field">
                <label>Warmup ratio</label>
                <input type="number" step="0.01" min={0} max={0.5} value={hp.warmup_ratio} onChange={setNum("warmup_ratio")} />
              </div>
            </div>
            <div className="field-row">
              <div className="field">
                <label>Save every N steps</label>
                <input type="number" min={1} value={hp.save_steps} onChange={setNum("save_steps")} />
              </div>
              <div className="field">
                <label>Eval every N steps</label>
                <input type="number" min={1} value={hp.eval_steps} onChange={setNum("eval_steps")} />
              </div>
            </div>
            <div className="field">
              <label style={{ display: "flex", alignItems: "center", gap: 8, textTransform: "none" }}>
                <input
                  type="checkbox"
                  style={{ width: "auto" }}
                  checked={hp.gradient_checkpointing}
                  onChange={(e) => setHp((p) => ({ ...p, gradient_checkpointing: e.target.checked }))}
                />
                Gradient checkpointing (lower VRAM, slower)
              </label>
            </div>
          </div>
        )}
      </div>

      <button type="submit" className="primary" disabled={!canSubmit}>
        {submitting ? "Starting…" : "Run fine-tune"}
      </button>
    </form>
  );
}
