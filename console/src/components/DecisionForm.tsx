import { useState } from "react";

import type { Decision } from "../api/endpoints";
import { Button, Card, inputClass } from "./ui";

export function DecisionForm({ onDecide }: { onDecide: (decision: Decision) => Promise<void> }) {
  const [comment, setComment] = useState("");
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState(false);

  async function decide(decision: Decision["decision"]) {
    const text = comment.trim();
    setMissing(decision === "reject" && !text);
    if (decision === "reject" && !text) return;
    setBusy(true);
    await onDecide({ decision, comment: text || null });
    setBusy(false);
  }

  return (
    <Card title="Decision">
      <label className="block text-sm">
        Comment
        <textarea
          value={comment}
          maxLength={2000}
          aria-invalid={missing}
          onChange={(event) => setComment(event.target.value)}
          className={inputClass}
        />
      </label>
      {missing && <p className="text-sm text-red-700">A rejection needs a comment.</p>}
      <div className="flex gap-3">
        <Button disabled={busy} onClick={() => decide("approve")}>
          Approve
        </Button>
        <Button disabled={busy} onClick={() => decide("reject")}>
          Reject
        </Button>
      </div>
    </Card>
  );
}
