import { useState } from "react";
import type { LeadRun } from "../types";

interface Props {
  run: LeadRun | null;
}

/** The full story behind one lead: verdict, evidence, hook, pitch, critiques.
 *
 * Every empty state here is written out rather than left blank. "No hooks" and
 * "pitch didn't survive" are real outcomes the tool is supposed to produce, and
 * a blank panel makes them look like a bug.
 */
export default function LeadDetail({ run }: Props) {
  const [showTranscript, setShowTranscript] = useState(false);
  const [copied, setCopied] = useState(false);

  if (!run) {
    return (
      <section className="detail empty">
        <p>Select a lead to see the reasoning, the hook and the pitch.</p>
      </section>
    );
  }

  const verdict = run.qualification;
  const pitch = run.pitch;

  function copyPitch() {
    if (!pitch?.final) return;
    const text = `Subject: ${pitch.final.subject}\n\n${pitch.final.body}`;
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }

  return (
    <section className="detail">
      <header className="detail-header">
        <span className={`chip ${(verdict?.label ?? "low_data").toLowerCase()}`}>
          {verdict?.label ?? "LOW_DATA"}
        </span>
        <h2>{verdict?.profile?.name ?? run.url}</h2>
        <a href={run.url} target="_blank" rel="noreferrer">
          {run.url}
        </a>
        {run.duration_ms != null && (
          <span className="muted"> · {(run.duration_ms / 1000).toFixed(1)}s</span>
        )}
      </header>

      <p className="reason">{verdict?.reason}</p>

      {/* --- Evidence the verdict rests on ------------------------------- */}
      {verdict?.evidence && verdict.evidence.length > 0 && (
        <div className="block">
          <h3>Evidence from their site</h3>
          <ul className="quotes">
            {verdict.evidence.map((quote, index) => (
              <li key={index}>“{quote}”</li>
            ))}
          </ul>
        </div>
      )}

      {/* --- Existing coverage ------------------------------------------- */}
      {verdict?.coverage && (
        <div className="block">
          <h3>
            Existing coverage{" "}
            <span className="count">{verdict.coverage.article_count}</span>
          </h3>
          {!verdict.coverage.checked && (
            <p className="warn">
              Coverage could not be checked — every provider failed. This is not a
              finding of "no press".
            </p>
          )}
          {verdict.coverage.checked && verdict.coverage.providers_failed.length > 0 && (
            <p className="muted small">
              Note: {verdict.coverage.providers_failed.join(", ")}{" "}
              {verdict.coverage.providers_failed.length === 1 ? "was" : "were"}{" "}
              unavailable ({Object.values(verdict.coverage.provider_errors).join("; ")}) —
              the coverage above is still complete, from{" "}
              {verdict.coverage.providers_ok.join(", ") || "the other source"}.
            </p>
          )}
          {verdict.coverage.article_count === 0 && verdict.coverage.checked && (
            <p className="muted">Nothing found in the last three months.</p>
          )}
          <ul className="articles">
            {verdict.coverage.articles.slice(0, 6).map((article) => (
              <li key={article.url}>
                <span className={`tier ${article.outlet_tier}`}>
                  {article.outlet_tier}
                </span>
                <a href={article.url} target="_blank" rel="noreferrer">
                  {article.title}
                </a>
                <span className="muted"> — {article.domain}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* --- The hook ----------------------------------------------------- */}
      <div className="block">
        <h3>Timely hook</h3>
        {run.hooks.length === 0 ? (
          <p className="muted">{run.hooks_note ?? "No hook found."}</p>
        ) : (
          <ul className="hooks">
            {run.hooks.map((hook) => (
              <li key={hook.source_url}>
                <div className="hook-top">
                  <span className={`chip ${hook.strength}`}>{hook.strength}</span>
                  <strong>{hook.topic}</strong>
                  <span className="muted"> · {hook.days_old}d old</span>
                </div>
                <p>{hook.company_angle}</p>
                <a href={hook.source_url} target="_blank" rel="noreferrer">
                  {hook.source_title}
                </a>
                <span className="muted"> — {hook.source_domain}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* --- The pitch ---------------------------------------------------- */}
      <div className="block">
        <h3>
          Pitch{" "}
          {pitch?.final && (
            <span className={pitch.survived ? "chip strong" : "chip forced"}>
              {pitch.survived ? "survived the editor" : "not sendable"}
            </span>
          )}
        </h3>

        {!pitch?.final ? (
          <p className="muted">{pitch?.note ?? "No pitch written."}</p>
        ) : (
          <>
            {!pitch.survived && pitch.note && <p className="warn">{pitch.note}</p>}
            <div className="pitch">
              <p className="subject">
                <strong>Subject:</strong> {pitch.final.subject}
              </p>
              <p className="body">{pitch.final.body}</p>
              {pitch.final.proof_points.length > 0 && (
                <ul className="proof">
                  {pitch.final.proof_points.map((point, index) => (
                    <li key={index}>{point}</li>
                  ))}
                </ul>
              )}
              {pitch.final.target_outlets.length > 0 && (
                <p className="muted">
                  Send to: {pitch.final.target_outlets.join(", ")}
                </p>
              )}
              <button onClick={copyPitch}>{copied ? "Copied" : "Copy pitch"}</button>
            </div>
          </>
        )}

        {/* The rejected attempts are the point — they are what makes the
            surviving draft worth trusting. */}
        {pitch && pitch.rounds.length > 0 && (
          <div className="transcript">
            <button className="link" onClick={() => setShowTranscript(!showTranscript)}>
              {showTranscript ? "Hide" : "Show"} what the editor rejected (
              {pitch.rounds.length} round{pitch.rounds.length === 1 ? "" : "s"})
            </button>
            {showTranscript &&
              pitch.rounds.map((round) => (
                <div className="round" key={round.number}>
                  <h4>
                    Round {round.number}{" "}
                    <span className={`chip ${round.critique.verdict}`}>
                      {round.critique.verdict}
                    </span>
                  </h4>
                  <p className="draft-subject">{round.draft.subject}</p>
                  <p className="draft-body">{round.draft.body}</p>
                  {round.critique.objections.map((objection, index) => (
                    <div className="objection" key={index}>
                      <p className="problem">✗ {objection.problem}</p>
                      <p className="quote">“{objection.quote}”</p>
                      <p className="fix">→ {objection.fix}</p>
                    </div>
                  ))}
                  {round.critique.note && (
                    <p className="muted small">{round.critique.note}</p>
                  )}
                </div>
              ))}
          </div>
        )}
      </div>
    </section>
  );
}
