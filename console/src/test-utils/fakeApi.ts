import { vi } from "vitest";

export interface Call {
  route: string;
  path: string;
  headers: Headers;
  body: unknown;
}
type Answer = unknown | ((call: Call) => unknown);

/** A response with an error status, in the shape the api uses. */
export const failure = (status: number, detail: unknown) => Response.json({ detail }, { status });

/**
 * Replace fetch. Routes are keyed like "GET /requests" (query strings are ignored) and answer with
 * JSON data, a Response, or a function returning either. Returns the calls made.
 */
export function fakeApi(routes: Record<string, Answer>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const route = `${init.method ?? "GET"} ${path.split("?")[0]}`;
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    const call = { route, path, headers: new Headers(init.headers), body };
    calls.push(call);
    if (!(route in routes)) return failure(404, `no fake answer for ${route}`);
    const answer = routes[route];
    const result = typeof answer === "function" ? answer(call) : answer;
    return result instanceof Response ? result.clone() : Response.json(result);
  });
  return calls;
}
