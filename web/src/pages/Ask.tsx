import { useState, type SyntheticEvent } from "react";
import { Link } from "react-router";

import { ApiError } from "@/api/errors";
import { useAsk } from "@/api/hooks";
import { PageHeader } from "@/components/AppShell";
import { Alert, ErrorAlert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { TextArea } from "@/components/ui/Field";
import { isUlid } from "@/lib/ids";

const MAX = 500;

function notEnabled(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.code === "unavailable");
}

export function Ask() {
  const ask = useAsk();
  const [question, setQuestion] = useState("");

  function submit(event: SyntheticEvent) {
    event.preventDefault();
    const q = question.trim();
    if (q) ask.mutate(q);
  }

  const answer = ask.data;
  return (
    <>
      <PageHeader
        title="Ask"
        description="Ask a question about what your images say. Answers cite the images they used."
      />
      <form onSubmit={submit} className="flex flex-col gap-3">
        <TextArea
          label="Your question"
          placeholder="e.g. What was the total on the March invoice?"
          maxLength={MAX}
          hint={`${String(question.length)}/${String(MAX)}`}
          value={question}
          onChange={(e) => {
            setQuestion(e.target.value);
          }}
        />
        <div>
          <Button type="submit" busy={ask.isPending} disabled={!question.trim()}>
            Ask
          </Button>
        </div>
      </form>

      <div className="mt-6">
        {ask.isPending && (
          <p role="status" className="text-sm text-subtle">
            Reading your images and writing an answer. The model runs on a small server, so this can
            take a minute or two.
          </p>
        )}
        {ask.isError &&
          (notEnabled(ask.error) ? (
            <Alert tone="warn" title="Ask isn't available right now">
              This server has no language model configured, or it is not responding.
            </Alert>
          ) : (
            <ErrorAlert error={ask.error} title="Couldn't answer" />
          ))}
        {answer && (
          <Card className="p-5">
            {!answer.grounded && (
              <div className="mb-3">
                <Alert tone="info">Nothing in your images answered this question.</Alert>
              </div>
            )}
            {/* Model output is untrusted: plain text only, never markup. */}
            <p className="whitespace-pre-wrap text-sm leading-relaxed">{answer.answer}</p>
            <div className="mt-4 border-t border-line pt-3 text-xs text-subtle">
              Read {answer.sources} image(s)
              {answer.citations.length > 0 && (
                <>
                  {" · Sources: "}
                  {answer.citations
                    .filter((id) => isUlid(id))
                    .map((id, i) => (
                      <span key={id}>
                        {i > 0 && ", "}
                        <Link
                          to={`/assets/${id}`}
                          className="font-mono text-accent hover:underline"
                        >
                          {id.slice(-6)}
                        </Link>
                      </span>
                    ))}
                </>
              )}
            </div>
          </Card>
        )}
      </div>
    </>
  );
}
