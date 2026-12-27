import type {
  ApprovalDetail,
  PurchaseRequest,
  Quotation,
  RunDetail,
  RunUsage,
  Supplier,
  TimelineEvent,
} from "../api/endpoints";
import { REQUESTER } from "./renderApp";

export const DRAFT: PurchaseRequest = {
  id: "r1",
  requester_id: REQUESTER.user_id,
  title: "Laptops for the new team",
  description: "Ten business laptops",
  category: "laptops",
  sku: "LAP-BIZ-14",
  quantity: 10,
  needed_by: "2099-01-31",
  budget_inr: 1200000,
  scenario: null,
  status: "draft",
  created_at: "2026-01-01T10:00:00Z",
  quotation_count: 0,
};
export const SUBMITTED: PurchaseRequest = { ...DRAFT, status: "submitted", quotation_count: 1 };

export const SUPPLIERS: Supplier[] = [
  { id: 1, name: "Zentavo Compute" },
  { id: 2, name: "Other Supplies" },
];

export const QUOTATION: Quotation = {
  id: "q1",
  supplier_id: 1,
  supplier_name: "Zentavo Compute",
  original_filename: "quote.pdf",
  file_hash: "0".repeat(64),
  size_bytes: 2048,
  page_count: 2,
  created_at: "2026-01-01T10:05:00Z",
};

export const USAGE: RunUsage = {
  llm_calls: 9,
  input_tokens: 5200,
  output_tokens: 810,
  by_model: {},
  extraction_cache_hits: 0,
  extraction_cache_misses: 1,
  request_kind: "first",
  wall_time_s: 12.5,
  estimated_cost_usd: null,
  extraction_cost_usd: null,
  estimated_cost_inr: null,
};

export const RUN: RunDetail = {
  id: "run1",
  request_id: "r1",
  status: "running",
  error: null,
  started_at: "2026-01-01T10:10:00Z",
  finished_at: null,
  current_node: "planner",
  approval_id: null,
  events_dropped: 0,
  usage: USAGE,
};

const event = (
  seq: number,
  node: string | null,
  event_type: string,
  payload: Record<string, unknown>,
): TimelineEvent => ({ seq, node, event_type, payload, ts: "2026-01-01T10:10:01Z" });

export const EVENTS: TimelineEvent[] = [
  event(1, null, "status_changed", { status: "running" }),
  event(2, "intake", "node_started", { langgraph_step: 1 }),
  event(3, "supplier_intel", "tool_called", {
    tool: "get_delivery_estimate",
    attempt: 1,
    ok: false,
    duration_ms: 40,
  }),
  event(4, "supplier_intel", "tool_called", {
    tool: "get_delivery_estimate",
    attempt: 2,
    ok: true,
    duration_ms: 1500,
  }),
];

const quote = {
  supplier_id: 1,
  supplier_name: "Zentavo Compute",
  document_id: "d1",
  matched_line_no: 1,
  sku_matched: true,
  quoted_qty: 10,
  requested_qty: 10,
  unit_price_inr: 82000,
  comparable_total_inr: 989430,
  landed_total_inr: 989430,
  delivery_days: 12,
  performance_score: 0.91,
  score: 0.95,
  within_budget: false,
  warnings: [],
  rationale: "",
};
const overBudget = {
  total_inr: 989430,
  budget_inr: 900000,
  over_budget: true,
  over_by_inr: 89430,
  over_by_pct: 9.94,
};

export const APPROVAL: ApprovalDetail = {
  id: "a1",
  status: "open",
  run_id: "run1",
  run_status: "awaiting_approval",
  request_id: "r1",
  request_title: DRAFT.title,
  requester_id: REQUESTER.user_id,
  requested_at: "2026-01-01T10:00:00Z",
  summary: "Ten laptops from Zentavo Compute",
  total_inr: overBudget.total_inr,
  budget_inr: overBudget.budget_inr,
  over_budget: true,
  can_decide: true,
  decided_by: null,
  decided_at: null,
  comment: null,
  payload: {
    ...overBudget,
    summary: "Ten laptops from Zentavo Compute",
    difference_inr: 89430,
    comparison: {
      rows: [
        quote,
        {
          ...quote,
          supplier_id: 2,
          supplier_name: "Other Supplies",
          document_id: "d2",
          landed_total_inr: 880000,
          delivery_days: null,
          within_budget: true,
          warnings: ["tax_missing"],
        },
      ],
      weights: { price: 0.5 },
      budget_inr: overBudget.budget_inr,
    },
    policy: {
      ...overBudget,
      approval_required: true,
      required_role: "approver",
      threshold_inr: 500000,
      evaluated_total_inr: 989430,
      citations: ["policy:budget#1"],
      policy_context_missing: false,
      findings: [
        {
          code: "budget_exceeded",
          text: "The order costs more than its budget.",
          citation_id: "policy:budget#1",
        },
      ],
    },
    recommendation: {
      ...overBudget,
      chosen_supplier_id: 1,
      chosen_document_id: "d1",
      alternatives: [2],
      approval_required: true,
      rationale: "Reliable deliveries justify the price.",
      risks: [],
      citations: [],
      confidence: 0.8,
      data_gaps: ["delivery_estimate"],
      warnings: ["quote:d2:subtotal_mismatch"],
    },
    data_gaps: ["delivery_estimate"],
    warnings: ["quote:d2:subtotal_mismatch"],
  },
};
