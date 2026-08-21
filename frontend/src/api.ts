import type { LeadRun } from "./types";

// Vite proxies /api to the FastAPI backend (see vite.config.ts).
const BASE = "/api";

/** Turn a failed response into one short, human sentence.
 *
 * FastAPI/Pydantic validation errors come back as a JSON body like
 * `{"detail": [{"msg": "...", "loc": [...], "url": "https://errors.pydantic.dev/..."}]}`.
 * Dumping that raw is exactly the "unnecessary detail" a user doesn't want —
 * this pulls out just the message.
 */
async function readError(response: Response): Promise<string> {
  const text = await response.text();
  try {
    const data = JSON.parse(text);
    const detail = data?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      return detail[0]?.msg || "That request wasn't valid.";
    }
  } catch {
    // not JSON — fall through to a generic message
  }
  if (response.status >= 500) {
    return "Something went wrong on the server. Try again in a moment.";
  }
  if (response.status === 404) return "Not found.";
  return `Request failed (${response.status}).`;
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${BASE}${path}`);
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}

/** One URL through the whole pipeline: qualify, hook, pitch. */
export function runPipeline(url: string): Promise<LeadRun> {
  return post<LeadRun>("/pipeline", { url });
}

/** Several URLs, run sequentially by the backend and returned ranked. */
export function runBatch(urls: string[]): Promise<LeadRun[]> {
  return post<LeadRun[]>("/pipeline/batch", { urls });
}

export interface ListRunsOptions {
  limit?: number;
  offset?: number;
  label?: string;
}

/** A page of previously stored runs, ranked best-first. */
export function listRuns(options: ListRunsOptions = {}): Promise<LeadRun[]> {
  const params = new URLSearchParams();
  params.set("limit", String(options.limit ?? 100));
  params.set("offset", String(options.offset ?? 0));
  if (options.label) params.set("label", options.label);
  return get<LeadRun[]>(`/runs?${params.toString()}`);
}

/** How many stored runs match this filter — for pagination. */
export function countRuns(label?: string): Promise<number> {
  const params = new URLSearchParams();
  if (label) params.set("label", label);
  return get<{ total: number }>(`/runs/count?${params.toString()}`).then(
    (result) => result.total
  );
}

export function health(): Promise<{ llm: string }> {
  return get<{ llm: string }>("/health");
}
