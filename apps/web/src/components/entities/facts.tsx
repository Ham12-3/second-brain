import Link from "next/link";

import { type Fact, formatDate, humanise, splitFacts } from "@/lib/library";

function source(fact: Fact) {
  return fact.source_note_id ? (
    <Link href={`/notes/${fact.source_note_id}`} className="hover:underline">
      source
    </Link>
  ) : null;
}

export function Facts({ facts }: { facts: Fact[] }) {
  const { current, history } = splitFacts(facts);
  if (facts.length === 0) return <p className="text-muted-foreground text-sm">No facts yet.</p>;
  return (
    <div className="space-y-3">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm" aria-label="Current facts">
        {current.map((f) => (
          <div key={f.id} className="contents">
            <dt className="text-muted-foreground">{humanise(f.predicate)}</dt>
            <dd>
              {f.value}{" "}
              <span className="text-muted-foreground text-xs">
                {f.valid_from ? `since ${formatDate(f.valid_from)} · ` : ""}
                {source(f)}
              </span>
            </dd>
          </div>
        ))}
      </dl>
      {history.length ? (
        <details className="text-sm">
          <summary className="text-muted-foreground cursor-pointer">
            History ({history.length})
          </summary>
          <ul className="mt-2 space-y-1" aria-label="Fact history">
            {history.map((f) => (
              <li key={f.id} className="text-muted-foreground">
                <span className="line-through">
                  {humanise(f.predicate)}: {f.value}
                </span>{" "}
                <span className="text-xs">
                  {f.valid_from ? `from ${formatDate(f.valid_from)} ` : ""}
                  {f.valid_to ? `until ${formatDate(f.valid_to)} · ` : "· "}
                  {source(f)}
                </span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}
