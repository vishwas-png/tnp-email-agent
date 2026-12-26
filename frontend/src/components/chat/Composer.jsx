import { useState } from "react";
import { SendHorizontal, Square } from "lucide-react";
import { Button } from "@/components/ui/button";

const MAX_CHARS = 500; // same limit as the backend

function Composer({ busy, onSend, onStop }) {
  const [text, setText] = useState("");
  const canSend = text.trim() && !busy;

  function send() {
    if (!canSend) return;
    onSend(text);
    setText("");
  }

  function handleKeyDown(event) {
    // isComposing: Enter that only confirms a word in an input-method keyboard must not send.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      send();
    }
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
      className="flex items-end gap-2 rounded-3xl border bg-popover p-1.5 pl-4 shadow-lg focus-within:ring-2 focus-within:ring-ring"
    >
      <textarea
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={handleKeyDown}
        rows={1}
        maxLength={MAX_CHARS}
        placeholder="Ask about your notices"
        aria-label="Your question"
        className="field-sizing-content max-h-32 min-h-9 flex-1 resize-none bg-transparent py-1.5 text-base outline-none placeholder:text-muted-foreground"
      />
      {busy ? (
        <Button type="button" size="icon" variant="secondary" className="rounded-full" onClick={onStop} aria-label="Stop answering">
          <Square className="fill-current" />
        </Button>
      ) : (
        <Button type="submit" size="icon" className="rounded-full" disabled={!canSend} aria-label="Send question">
          <SendHorizontal />
        </Button>
      )}
    </form>
  );
}

export default Composer;
