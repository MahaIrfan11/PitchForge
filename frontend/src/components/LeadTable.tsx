import type { LeadRun } from "../types";

interface Props {
  runs: LeadRun[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

/** What each lead looks like at a glance: verdict, hook, whether it's sendable. */
export default function LeadTable({ runs, selectedId, onSelect }: Props) {
  if (runs.length === 0) {
    return (
      <aside className="lead-list empty">
        <p>No leads yet. Paste some company URLs above and run the pipeline.</p>
      </aside>
    );
  }

  return (
    <aside className="lead-list">
      <h2>
        Leads <span className="count">{runs.length}</span>
      </h2>
      <ul>
        {runs.map((run) => {
          const verdict = run.qualification;
          const label = verdict?.label ?? "LOW_DATA";
          const name = verdict?.profile?.name ?? run.url;
          const sendable = run.pitch?.survived === true;

          return (
            <li key={run.id}>
              <button
                className={run.id === selectedId ? "lead selected" : "lead"}
                onClick={() => onSelect(run.id)}
              >
                <div className="lead-top">
                  <span className={`chip ${label.toLowerCase()}`}>{label}</span>
                  <span className="lead-name">{name}</span>
                </div>
                <div className="lead-meta">
                  {verdict?.scores && (
                    <span>
                      {verdict.scores.story_signals} signal
                      {verdict.scores.story_signals === 1 ? "" : "s"} ·{" "}
                      {verdict.scores.articles_found} article
                      {verdict.scores.articles_found === 1 ? "" : "s"}
                    </span>
                  )}
                  {run.hooks.length > 0 && <span>· {run.hooks.length} hook</span>}
                  {sendable && <span className="ready">· pitch ready</span>}
                </div>
              </button>
            </li>
          );
        })}
      </ul>
    </aside>
  );
}
