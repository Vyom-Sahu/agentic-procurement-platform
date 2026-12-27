/** The api calls the console makes, typed from the generated schema. */

import { get, post, postFile, postForm, remove } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type Principal = Schemas["Principal"];
export type PurchaseRequest = Schemas["RequestOut"];
export type RequestDraft = Schemas["RequestCreate"];
export type Quotation = Schemas["QuotationOut"];
export type Supplier = Schemas["SupplierOption"];
export type RunSummary = Schemas["RunSummary"];
export type RunDetail = Schemas["RunDetail"];
export type RunUsage = Schemas["RunUsage"];
export type TimelineEvent = Schemas["TimelineEvent"];
export type ApprovalSummary = Schemas["ApprovalSummary"];
export type ApprovalDetail = Schemas["ApprovalDetail"];
export type Decision = Schemas["ApprovalDecision"];
export type ChainStatus = Schemas["ChainStatus"];

export const login = (email: string, password: string) =>
  postForm<Schemas["TokenResponse"]>("/auth/token", { username: email, password });
export const fetchMe = () => get<Principal>("/auth/me");

export const listRequests = () => get<PurchaseRequest[]>("/requests");
export const createRequest = (draft: RequestDraft) => post<PurchaseRequest>("/requests", draft);
export const getRequest = (id: string) => get<PurchaseRequest>(`/requests/${id}`);

export const listSuppliers = (category: string) =>
  get<Supplier[]>(`/suppliers?${new URLSearchParams({ category })}`);
export const listQuotations = (requestId: string) =>
  get<Quotation[]>(`/requests/${requestId}/quotations`);
export const deleteQuotation = (requestId: string, id: string) =>
  remove(`/requests/${requestId}/quotations/${id}`);
export const uploadQuotation = (requestId: string, file: File, supplierId: number) =>
  postFile<Quotation>(`/requests/${requestId}/quotations`, file, {
    supplier_id: String(supplierId),
  });
export const submitRequest = (requestId: string) =>
  post<Schemas["SubmitResponse"]>(`/requests/${requestId}/submit`);

export const listRuns = (requestId: string) => get<RunSummary[]>(`/runs?request_id=${requestId}`);
export const getRun = (id: string) => get<RunDetail>(`/runs/${id}`);

/** All timeline events after a sequence number. */
export async function getTimeline(runId: string, afterSeq: number): Promise<TimelineEvent[]> {
  const events: TimelineEvent[] = [];
  let after: number | null = afterSeq;
  while (after !== null) {
    const page: Schemas["TimelinePage"] = await get(`/runs/${runId}/timeline?after_seq=${after}`);
    events.push(...page.items);
    after = page.next_after_seq;
  }
  return events;
}

export const listOpenApprovals = () => get<ApprovalSummary[]>("/approvals?status=open");
export const getApproval = (id: string) => get<ApprovalDetail>(`/approvals/${id}`);
export const decideApproval = (id: string, decision: Decision) =>
  post<Schemas["DecisionAccepted"]>(`/approvals/${id}/decision`, decision);
export const verifyAudit = () => get<Record<string, ChainStatus>>("/admin/audit/verify");
