import { useEffect, useState } from "react";
import { countRuns, health, listRuns, runBatch } from "./api";
import { parseUrlLines } from "./urls";
import LeadTable from "./components/LeadTable";
import LeadDetail from "./components/LeadDetail";
import Pagination from "./components/Pagination";
import type { LeadRun } from "./types";

const PLACEHOLDER = `https://example-company.com
https://another-company.co.uk`;

const PAGE_SIZE = 10;
const LABELS = ["PITCH", "MAYBE", "SKIP", "LOW_DATA"] as const;

type Tab = "latest" | "history";

export default function App() {
  const [urls, setUrls] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [extractor, setExtractor] = useState<string>("");

  // Two independent lists: what you just ran, and everything ever run.
  // Keeping them separate means a fresh batch is never buried by page 3 of
  // old history, and old history is never wiped by a fresh batch.
  const [tab, setTab] = useState<Tab>("history");
  const [latestRuns, setLatestRuns] = useState<LeadRun[]>([]);
  const [historyRuns, setHistoryRuns] = useState<LeadRun[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyPage, setHistoryPage] = useState(0);
  const [historyLabel, setHistoryLabel] = useState<string>("");
  const [historyLoading, setHistoryLoading] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    health()
      .then((h) => setExtractor(h.llm))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    if (tab !== "history") return;
    let cancelled = false;
    setHistoryLoading(true);
    Promise.all([
      listRuns({
        limit: PAGE_SIZE,
        offset: historyPage * PAGE_SIZE,
        label: historyLabel || undefined,
      }),
      countRuns(historyLabel || undefined),
    ])
      .then(([runs, total]) => {
        if (cancelled) return;
        setHistoryRuns(runs);
        setHistoryTotal(total);
      })
      .catch(() => undefined)
      .finally(() => {
        if (!cancelled) setHistoryLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [tab, historyPage, historyLabel]);

  async function handleRun() {
    const { ok, errors } = parseUrlLines(urls);
    if (errors.length > 0) {
      setError(
        errors.length === 1
          ? errors[0]
          : `${errors[0]} (and ${errors.length - 1} more line${errors.length - 1 === 1 ? "" : "s"})`
      );
      return;
    }
    if (ok.length === 0) return;
    if (ok.length > 25) {
      setError(`Up to 25 links per run — you gave ${ok.length}. Trim the list and try again.`);
      return;
    }

    setBusy(true);
    setError(null);
    try {
      const results = await runBatch(ok);
      setLatestRuns(results);
      setSelectedId(results[0]?.id ?? null);
      setTab("latest");
      // The new runs are now persisted; next visit to History should show them.
      setHistoryPage(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  function selectTab(next: Tab) {
    setTab(next);
    const list = next === "latest" ? latestRuns : historyRuns;
    setSelectedId(list[0]?.id ?? null);
  }

  const runs = tab === "latest" ? latestRuns : historyRuns;
  const selected = runs.find((run) => run.id === selectedId) ?? null;

  return (
    <div className="app">
      <header>
        <h1>PitchForge</h1>
        <p className="subtitle">
          Qualify a company, find a timely hook, write a pitch and try to kill it.
        </p>
        {extractor && (
          <p className={extractor.includes("heuristic") ? "banner warn" : "banner ok"}>
            {extractor.includes("heuristic")
              ? "Running the offline extractor — results are keyword matches, not model judgement. Set PITCHFORGE_ANTHROPIC_API_KEY or PITCHFORGE_OPENAI_API_KEY for real analysis."
              : `Extractor: ${extractor}`}
          </p>
        )}
      </header>

      <section className="input-panel">
        <label htmlFor="urls">Company websites, one per line</label>
        <textarea
          id="urls"
          rows={4}
          value={urls}
          placeholder={PLACEHOLDER}
          onChange={(event) => setUrls(event.target.value)}
          disabled={busy}
        />
        <button onClick={handleRun} disabled={busy || urls.trim() === ""}>
          {busy ? "Running…" : "Run pipeline"}
        </button>
        {busy && (
          <p className="hint">
            Each site takes 20–40 seconds — scraping, then a rate-limited news
            search, then the write/critique rounds.
          </p>
        )}
        {error && <p className="error">{error}</p>}
      </section>

      <nav className="tabs">
        <button
          className={tab === "latest" ? "tab active" : "tab"}
          onClick={() => selectTab("latest")}
        >
          Latest run{latestRuns.length > 0 ? ` (${latestRuns.length})` : ""}
        </button>
        <button
          className={tab === "history" ? "tab active" : "tab"}
          onClick={() => selectTab("history")}
        >
          History{historyTotal > 0 ? ` (${historyTotal})` : ""}
        </button>

        {tab === "history" && (
          <select
            className="label-filter"
            value={historyLabel}
            onChange={(event) => {
              setHistoryLabel(event.target.value);
              setHistoryPage(0);
            }}
          >
            <option value="">All verdicts</option>
            {LABELS.map((label) => (
              <option key={label} value={label}>
                {label}
              </option>
            ))}
          </select>
        )}
      </nav>

      <main className="columns">
        <div className="left-column">
          {tab === "latest" && latestRuns.length === 0 ? (
            <aside className="lead-list empty">
              <p>Run the pipeline above to see leads here.</p>
            </aside>
          ) : (
            <LeadTable runs={runs} selectedId={selectedId} onSelect={setSelectedId} />
          )}
          {tab === "history" && (
            <>
              {historyLoading && <p className="hint">Loading…</p>}
              <Pagination
                page={historyPage}
                pageSize={PAGE_SIZE}
                total={historyTotal}
                onChange={setHistoryPage}
              />
            </>
          )}
        </div>
        <LeadDetail run={selected} />
      </main>
    </div>
  );
}
