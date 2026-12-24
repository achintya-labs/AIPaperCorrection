import { flexRender, type Header } from "@tanstack/react-table";

/** A table header cell for TanStack Table: a button that cycles ascending → descending → unsorted, with aria-sort. */
export default function SortTh<T>({ header }: { header: Header<T, unknown> }) {
  const col = header.column;
  const sorted = col.getIsSorted();
  const meta = col.columnDef.meta as { title?: string; width?: number } | undefined;
  const label = header.isPlaceholder ? null : flexRender(col.columnDef.header, header.getContext());
  const canSort = col.getCanSort();
  return (
    <th
      aria-sort={canSort ? (sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none") : undefined}
      title={meta?.title}
      style={meta?.width ? { width: meta.width } : undefined}
    >
      {canSort ? (
        <button type="button" className="sort-btn" onClick={col.getToggleSortingHandler()}>
          {label}
          <span className="sort-arrow" aria-hidden="true">
            {sorted === "asc" ? "▲" : sorted === "desc" ? "▼" : "↕"}
          </span>
        </button>
      ) : (
        label
      )}
    </th>
  );
}
