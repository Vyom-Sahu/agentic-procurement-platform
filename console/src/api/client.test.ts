import { expect, test, vi } from "vitest";

import { failure, fakeApi } from "../test-utils/fakeApi";
import { get, setSession, setUnauthorizedHandler } from "./client";
import { uploadQuotation } from "./endpoints";

test("sends the bearer header once there is a session", async () => {
  const calls = fakeApi({ "GET /requests": [] });
  await get("/requests");
  setSession("abc");
  await get("/requests");
  expect(calls.map((call) => call.headers.get("Authorization"))).toEqual([null, "Bearer abc"]);
});

test("uploads the file with its supplier", async () => {
  const calls = fakeApi({ "POST /requests/r1/quotations": { id: "q1" } });
  const file = new File(["%PDF-"], "quote.pdf", { type: "application/pdf" });
  await uploadQuotation("r1", file, 7);
  const form = calls[0]!.body as FormData;
  expect((form.get("file") as File).name).toBe("quote.pdf");
  expect(form.get("supplier_id")).toBe("7");
  expect(calls[0]!.headers.has("Content-Type")).toBe(false);
});

test("a refused session is reported, wrong credentials are not", async () => {
  const handler = vi.fn();
  setUnauthorizedHandler(handler);
  fakeApi({ "GET /requests": failure(401, "expired") });
  await expect(get("/requests")).rejects.toThrow("expired");
  expect(handler).not.toHaveBeenCalled();
  setSession("old");
  await expect(get("/requests")).rejects.toThrow("expired");
  expect(handler).toHaveBeenCalledOnce();
});

test("validation errors name the field", async () => {
  const detail = [{ loc: ["body", "quantity"], msg: "must be positive" }];
  fakeApi({ "GET /requests": failure(422, detail) });
  await expect(get("/requests")).rejects.toThrow("quantity: must be positive");
});
