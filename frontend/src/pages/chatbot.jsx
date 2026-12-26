import { useEffect, useRef } from "react";
import { Plus, Sparkles } from "lucide-react";
import Composer from "@/components/chat/Composer";
import Exchange from "@/components/chat/Exchange";
import { Button } from "@/components/ui/button";
import { useChat } from "@/lib/use-chat";

const SUGGESTIONS = [
  "Which internships are still open?",
  "Did I miss any deadline this week?",
  "Are there any hackathons I can join?",
  "What is the CGPA relaxation rule?",
];
const NEAR_BOTTOM_PX = 160;

function Welcome({ onPick }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center py-8 text-center">
      <span className="grid size-14 place-items-center rounded-2xl bg-gradient-to-br from-primary to-placement text-primary-foreground shadow-xl shadow-primary/30">
        <Sparkles className="size-7" />
      </span>
      <h1 className="mt-5 text-3xl font-semibold tracking-tight">
        Ask your <span className="text-gradient-accent">notices</span>
      </h1>
      <p className="mt-2 max-w-md text-muted-foreground">
        Answers come only from your saved TNP emails, with the source shown below each one.
      </p>
      <ul className="mt-8 grid w-full max-w-xl gap-2 sm:grid-cols-2">
        {SUGGESTIONS.map((question) => (
          <li key={question}>
            <button
              type="button"
              onClick={() => onPick(question)}
              className="surface h-full w-full rounded-xl px-4 py-3 text-left text-sm transition-colors hover:border-primary/40 hover:bg-primary/5 focus-visible:ring-2 focus-visible:ring-ring"
            >
              {question}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Chatbot() {
  const { exchanges, busy, ask, retry, stop, clear } = useChat();
  const followAnswer = useRef(true);
  const last = exchanges.at(-1);

  useEffect(() => {
    // Follow the answer only while the reader is at the bottom; never pull them down from above.
    const onScroll = () => {
      const page = document.documentElement;
      followAnswer.current = page.scrollHeight - window.innerHeight - window.scrollY < NEAR_BOTTOM_PX;
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    if (last && followAnswer.current) window.scrollTo({ top: document.documentElement.scrollHeight });
  }, [last]);

  function send(question) {
    followAnswer.current = true;
    ask(question);
  }

  return (
    <div className="mx-auto flex min-h-[calc(100svh-13rem)] max-w-3xl flex-col">
      {exchanges.length === 0 ? (
        <Welcome onPick={send} />
      ) : (
        <div className="flex-1 space-y-8 pb-6">
          <div className="flex items-center justify-between">
            <h1 className="text-lg font-semibold tracking-tight">Chat</h1>
            <Button size="sm" variant="ghost" className="rounded-full" onClick={clear}>
              <Plus /> New chat
            </Button>
          </div>
          {exchanges.map((exchange) => (
            <Exchange key={exchange.id} exchange={exchange} onRetry={exchange === last ? retry : undefined} />
          ))}
        </div>
      )}

      {/* Announced once when finished, not word by word */}
      <p className="sr-only" role="status">
        {last?.status === "thinking" && "Searching your notices"}
        {last?.status === "done" && "Answer ready"}
      </p>

      <div className="sticky bottom-20 isolate z-20 md:bottom-4">
        {/* Fades out the chat behind the input, down to the screen edge (and behind the phone tab bar) */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -inset-x-2 -bottom-20 -top-6 -z-10 bg-linear-to-t from-background from-85% to-transparent md:-bottom-4"
        />
        <Composer busy={busy} onSend={send} onStop={stop} />
        <p className="mt-2 text-center text-xs text-muted-foreground">Can make mistakes. Check the source before a deadline.</p>
      </div>
    </div>
  );
}

export default Chatbot;
