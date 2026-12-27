/** The api calls the console makes, typed from the generated schema. */

import { get, post, postFile, postForm } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type Principal = Schemas["Principal"];
export type PurchaseRequest = Schemas["RequestOut"];
export type Quotation = Schemas["QuotationOut"];
export type ApprovalSummary = Schemas["ApprovalSummary"];
export type ChainStatus = Schemas["ChainStatus"];

export const login = (email: string, password: string) =>
  postForm<Schemas["TokenResponse"]>("/auth/token", { username: email, password });
export const fetchMe = () => get<Principal>("/auth/me");

export const listRequests = () => get<PurchaseRequest[]>("/requests");
export const uploadQuotation = (requestId: string, file: File, supplierId: number) =>
  postFile<Quotation>(`/requests/${requestId}/quotations`, file, {
    supplier_id: String(supplierId),
  });
export const submitRequest = (requestId: string) =>
  post<Schemas["SubmitResponse"]>(`/requests/${requestId}/submit`);

export const listOpenApprovals = () => get<ApprovalSummary[]>("/approvals?status=open");
export const verifyAudit = () => get<Record<string, ChainStatus>>("/admin/audit/verify");
