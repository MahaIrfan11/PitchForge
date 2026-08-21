interface Props {
  page: number; // 0-indexed
  pageSize: number;
  total: number;
  onChange: (page: number) => void;
}

/** Prev/Next pager for the history list. Renders nothing when there's only
 * one page — a pager with disabled buttons on both sides adds noise for no
 * benefit. */
export default function Pagination({ page, pageSize, total, onChange }: Props) {
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  if (pageCount <= 1) return null;

  const canPrev = page > 0;
  const canNext = page < pageCount - 1;

  return (
    <div className="pagination">
      <button
        className="page-button"
        onClick={() => onChange(page - 1)}
        disabled={!canPrev}
      >
        ← Prev
      </button>
      <span className="muted small">
        Page {page + 1} of {pageCount} · {total} lead{total === 1 ? "" : "s"}
      </span>
      <button
        className="page-button"
        onClick={() => onChange(page + 1)}
        disabled={!canNext}
      >
        Next →
      </button>
    </div>
  );
}
