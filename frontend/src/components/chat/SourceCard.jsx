import { useId } from "react";
import { ArrowUpRight, ChevronDown } from "lucide-react";
import { CategoryChip, DeadlineBadge } from "@/components/NoticeBadges";
import { formatDateTime, safeLink } from "@/lib/format";
import { cn } from "@/lib/utils";

function SourceCard({ source, open, onToggle, ref }) {
  const panelId = useId();
  const applyLink = source.apply_link && safeLink(source.apply_link);

  return (
    <li ref={ref} className={cn("surface scroll-mb-44 scroll-mt-24 rounded-xl transition-shadow", open && "ring-1 ring-primary/40")}>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        aria-controls={panelId}
        className="flex w-full items-center gap-3 rounded-xl p-3 text-left focus-visible:ring-2 focus-visible:ring-ring"
      >
        <span className="grid size-6 shrink-0 place-items-center rounded-md bg-primary/15 text-xs font-semibold text-primary">
          {source.number}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium">{source.company_name || source.subject}</span>
          <span className="block truncate text-xs text-muted-foreground">Received {formatDateTime(source.received_at)}</span>
        </span>
        <ChevronDown className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />
      </button>
      <div id={panelId} hidden={!open} className="space-y-2.5 border-t px-3 pb-3 pt-2.5 text-sm">
        <p className="break-words font-medium">{source.subject}</p>
        <div className="flex flex-wrap items-center gap-2">
          <CategoryChip category={source.category} />
          <DeadlineBadge deadline={source.deadline} />
          {source.deadline && <span className="text-xs text-muted-foreground">{formatDateTime(source.deadline)}</span>}
        </div>
        <p className="break-words leading-relaxed text-muted-foreground">{source.summary}</p>
        {applyLink && (
          <a href={applyLink} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-primary hover:underline">
            Apply link <ArrowUpRight className="size-3.5" />
          </a>
        )}
      </div>
    </li>
  );
}

export default SourceCard;
