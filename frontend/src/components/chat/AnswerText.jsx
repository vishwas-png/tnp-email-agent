// Shows the small part of Markdown the model uses: paragraphs, bullets, **bold** and [1] citations.
// It builds React elements, never raw HTML, because the text comes from an LLM that read outside emails.
// Links are left as plain text for the same reason: a bad email must not get a clickable link here.
const INLINE = /(\*\*.+?\*\*|\[\d{1,2}\])/g;
const BULLET = /^(\s*)(?:[-*•]|\d+\.)\s+(.*)$/;

function Inline({ text, cited, onCite }) {
  return text.split(INLINE).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={i} className="font-semibold">
          <Inline text={part.slice(2, -2)} cited={cited} onCite={onCite} />
        </strong>
      );
    }
    const number = Number(part.match(/^\[(\d{1,2})\]$/)?.[1]);
    if (number && cited.includes(number)) {
      return (
        <button
          key={i}
          type="button"
          onClick={() => onCite(number)}
          aria-label={`Show source ${number}`}
          className="mx-0.5 inline-grid h-5 min-w-5 place-items-center rounded-md bg-primary/15 px-1 align-text-top text-[11px] font-semibold text-primary transition-colors hover:bg-primary/25 focus-visible:ring-2 focus-visible:ring-ring"
        >
          {number}
        </button>
      );
    }
    return part;
  });
}

function AnswerText({ text, cited, onCite }) {
  return (
    <div className="space-y-2 break-words text-[15px] leading-relaxed">
      {text.split("\n").filter((line) => line.trim()).map((line, i) => {
        const bullet = line.match(BULLET);
        const content = <Inline text={bullet ? bullet[2] : line} cited={cited} onCite={onCite} />;
        if (!bullet) return <p key={i}>{content}</p>;
        return (
          <div key={i} className={bullet[1].length > 1 ? "flex gap-2.5 pl-5" : "flex gap-2.5"}>
            <span aria-hidden="true" className="mt-[0.6em] size-1.5 shrink-0 rounded-full bg-primary/60" />
            <div className="min-w-0">{content}</div>
          </div>
        );
      })}
    </div>
  );
}

export default AnswerText;
