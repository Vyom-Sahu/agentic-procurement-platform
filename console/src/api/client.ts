/** Thin fetch wrapper: bearer token, readable errors and sign-out when the token is refused. */

const STORAGE_KEY = "procurement.session";

let bearer = sessionStorage.getItem(STORAGE_KEY);
let onUnauthorized: () => void = () => {};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export function hasSession(): boolean {
  return bearer !== null;
}

export function setSession(value: string | null): void {
  bearer = value;
  if (value === null) sessionStorage.removeItem(STORAGE_KEY);
  else sessionStorage.setItem(STORAGE_KEY, value);
}

export function setUnauthorizedHandler(handler: () => void): void {
  onUnauthorized = handler;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function send<T>(method: string, path: string, body?: BodyInit, type?: string): Promise<T> {
  const headers = new Headers();
  if (bearer) headers.set("Authorization", `Bearer ${bearer}`);
  if (type) headers.set("Content-Type", type);
  const response = await fetch(path, { method, headers, body });
  if (!response.ok) {
    // Without a session, 401 means wrong credentials and belongs to the login form.
    if (response.status === 401 && bearer) onUnauthorized();
    throw new ApiError(response.status, await readError(response));
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

async function readError(response: Response): Promise<string> {
  const fallback = `The server answered with status ${response.status}`;
  try {
    const { detail } = await response.json();
    if (typeof detail === "string") return detail;
    // Validation errors arrive as a list of fields with messages.
    return detail.map((e: { loc: string[]; msg: string }) => `${e.loc.at(-1)}: ${e.msg}`).join("; ");
  } catch {
    return fallback;
  }
}

export const get = <T>(path: string) => send<T>("GET", path);

export const remove = (path: string) => send<void>("DELETE", path);

export const post = <T>(path: string, body?: unknown) =>
  body === undefined
    ? send<T>("POST", path)
    : send<T>("POST", path, JSON.stringify(body), "application/json");

export const postForm = <T>(path: string, fields: Record<string, string>) =>
  send<T>("POST", path, new URLSearchParams(fields));

/** The browser sets the multipart content type itself, with its boundary. */
export function postFile<T>(path: string, file: File, fields: Record<string, string>): Promise<T> {
  const form = new FormData();
  form.set("file", file);
  for (const [name, value] of Object.entries(fields)) form.set(name, value);
  return send<T>("POST", path, form);
}
