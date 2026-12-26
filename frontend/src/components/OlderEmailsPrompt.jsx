import { useState } from "react";
import { History, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { AuthError } from "@/api";
import { Button } from "@/components/ui/button";
import { useLoadOlder } from "@/lib/queries";

// Remembered per browser, so "No" (or "nothing found") is not asked again on every visit.
const storageKey = (id) => `olderEmailsAnswered:${id}`;

function wasAnswered(id) {
  try {
    return localStorage.getItem(storageKey(id)) === "1";
  } catch {
    return false;
  }
}

function OlderEmailsPrompt({ gmailMessageId }) {
  const [answered, setAnswered] = useState(() => wasAnswered(gmailMessageId));
  const { mutate, isPending } = useLoadOlder(gmailMessageId);
  if (answered) return null;

  function markAnswered() {
    setAnswered(true);
    try {
      localStorage.setItem(storageKey(gmailMessageId), "1");
    } catch {
      // ignore: worst case we ask again
    }
  }

  function load() {
    mutate(undefined, {
      onSuccess: ({ found }) => {
        markAnswered();
        if (found) {
          toast.success(`Found ${found} earlier email${found === 1 ? "" : "s"}. They appear after the next email check.`);
        } else {
          toast.info("No earlier emails with this heading in your Gmail.");
        }
      },
      onError: (error) => {
        if (!(error instanceof AuthError)) toast.error(error.message);
      },
    });
  }

  return (
    <div className="relative mt-3 rounded-lg border border-primary/25 bg-primary/5 p-3 text-xs">
      <p className="flex gap-2 leading-relaxed">
        <History className="mt-0.5 size-3.5 shrink-0 text-primary" />
        This is a reply. Load the earlier emails on this topic from your Gmail?
      </p>
      <div className="mt-2 flex gap-2 pl-5.5">
        <Button size="sm" className="h-7 rounded-full px-3 text-xs" onClick={load} disabled={isPending}>
          {isPending && <Loader2 className="size-3.5 animate-spin" />} Load them
        </Button>
        <Button size="sm" variant="ghost" className="h-7 rounded-full px-3 text-xs" onClick={markAnswered} disabled={isPending}>
          No thanks
        </Button>
      </div>
    </div>
  );
}

export default OlderEmailsPrompt;
