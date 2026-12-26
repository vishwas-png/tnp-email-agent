import { useEffect, useRef, useState } from "react";
import { AuthError, streamChat } from "@/api";

const HISTORY_TURNS = 6; // same limits as the backend
const HISTORY_CHARS = 4000;

let nextId = 0;

// One exchange = a question with its answer. status: "thinking" | "writing" | "done" | "stopped" | "error"
function newExchange(question) {
  return { id: ++nextId, question, answer: "", sources: [], cited: [], status: "thinking", error: null };
}

function toHistory(exchanges) {
  return exchanges
    .filter((e) => e.status === "done")
    .flatMap((e) => [
      { role: "user", content: e.question },
      { role: "assistant", content: e.answer.slice(0, HISTORY_CHARS) },
    ])
    .slice(-HISTORY_TURNS);
}

function applyEvent(exchange, { name, data }) {
  if (name === "sources") return { ...exchange, sources: data };
  if (name === "token") return { ...exchange, status: "writing", answer: exchange.answer + data };
  if (name === "done") return { ...exchange, status: "done", cited: data.cited };
  if (name === "error") return { ...exchange, status: "error", error: data };
  return exchange;
}

export function useChat() {
  const [exchanges, setExchanges] = useState([]);
  const controller = useRef(null);
  const last = exchanges.at(-1);
  const busy = last?.status === "thinking" || last?.status === "writing";

  // Leaving the page cancels the request, so it does not keep streaming to nobody.
  useEffect(() => () => controller.current?.abort(), []);

  async function run(question, previous) {
    const exchange = newExchange(question);
    const update = (change) => setExchanges((all) => all.map((e) => (e.id === exchange.id ? change(e) : e)));
    const abort = new AbortController();
    controller.current = abort;
    setExchanges([...previous, exchange]);

    try {
      await streamChat({
        message: question,
        history: toHistory(previous),
        signal: abort.signal,
        onEvent: (event) => update((e) => applyEvent(e, event)),
      });
    } catch (error) {
      if (abort.signal.aborted) {
        update((e) => ({ ...e, status: "stopped" }));
      } else if (!(error instanceof AuthError)) {
        // fetch throws a TypeError when the server cannot be reached
        const message = error instanceof TypeError ? "Can't reach the server. Check your connection." : error.message;
        update((e) => ({ ...e, status: "error", error: message }));
      }
    }
  }

  return {
    exchanges,
    busy,
    ask: (question) => !busy && question.trim() && run(question.trim(), exchanges),
    retry: () => !busy && last && run(last.question, exchanges.slice(0, -1)),
    stop: () => controller.current?.abort(),
    clear: () => {
      controller.current?.abort();
      setExchanges([]);
    },
  };
}
