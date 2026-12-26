import { useRef, useState } from "react";
import { motion } from "framer-motion";
import { RotateCcw, Sparkles, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import AnswerText from "./AnswerText";
import SourceCard from "./SourceCard";

function Thinking() {
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground">
      <span className="flex gap-1" aria-hidden="true">
        {[0, 1, 2].map((i) => (
          <span key={i} className="size-1.5 animate-bounce rounded-full bg-primary" style={{ animationDelay: `${i * 0.15}s` }} />
        ))}
      </span>
      Searching your notices…
    </p>
  );
}

function Exchange({ exchange, onRetry }) {
  const { question, answer, sources, cited, status, error } = exchange;
  const [openSource, setOpenSource] = useState(null);
  const cards = useRef({});
  const citedSources = sources.filter((s) => cited.includes(s.number));

  function showSource(number) {
    setOpenSource(number);
    // Wait a frame, so the card has its opened height when the browser scrolls to it.
    requestAnimationFrame(() => cards.current[number]?.scrollIntoView({ block: "nearest" }));
  }

  return (
    <motion.article initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="space-y-4">
      <h2 className="sr-only">Question</h2>
      <p className="ml-auto w-fit max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-[15px] text-primary-foreground">
        {question}
      </p>

      <div className="flex gap-3">
        <span className="hidden size-8 shrink-0 place-items-center rounded-full bg-gradient-to-br from-primary to-placement text-primary-foreground sm:grid">
          <Sparkles className="size-4" />
        </span>
        <div className="min-w-0 flex-1 space-y-4 sm:pt-1" aria-busy={status === "thinking" || status === "writing"}>
          <h2 className="sr-only">Answer</h2>
          {status === "thinking" && <Thinking />}
          {answer && <AnswerText text={answer} cited={cited} onCite={showSource} />}
          {status === "stopped" && <p className="text-sm text-muted-foreground">Stopped.</p>}
          {status === "error" && (
            <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm">
              <TriangleAlert className="size-4 shrink-0 text-destructive" />
              <span className="min-w-0 flex-1">{error}</span>
            </div>
          )}
          {onRetry && (status === "error" || status === "stopped") && (
            <Button size="sm" variant="secondary" className="rounded-full" onClick={onRetry}>
              <RotateCcw /> Try again
            </Button>
          )}

          {citedSources.length > 0 && (
            <section aria-label="Sources">
              <h3 className="mb-2 text-xs font-medium text-muted-foreground">
                {citedSources.length} source{citedSources.length === 1 ? "" : "s"}
              </h3>
              <ul className="grid items-start gap-2 sm:grid-cols-2">
                {citedSources.map((source) => (
                  <SourceCard
                    key={source.number}
                    ref={(node) => { cards.current[source.number] = node; }}
                    source={source}
                    open={openSource === source.number}
                    onToggle={() => setOpenSource(openSource === source.number ? null : source.number)}
                  />
                ))}
              </ul>
            </section>
          )}
        </div>
      </div>
    </motion.article>
  );
}

export default Exchange;
