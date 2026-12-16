import axios from "axios";

const localHost =
  typeof window !== "undefined" && location.hostname === "127.0.0.1"
    ? "127.0.0.1"
    : "localhost";
export const API =
  process.env.NEXT_PUBLIC_API_URL || `http://${localHost}:8000`;
export const api = axios.create({
  baseURL: API,
  withCredentials: true,
  timeout: 35000,
});

let refresh: Promise<void> | undefined;
export function refreshSession() {
  if (!refresh) {
    refresh = api
      .post("/auth/refresh")
      .then(() => undefined)
      .catch((error) => {
        if (axios.isAxiosError(error) && error.response?.status === 401) {
          window.dispatchEvent(new Event("aroma-signout"));
        }
        throw error;
      })
      .finally(() => {
        refresh = undefined;
      });
  }
  return refresh;
}

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const req = error.config;
    if (
      error.response?.status !== 401 ||
      !req ||
      req.retried ||
      /\/auth\/(refresh|signup|signin|logout|reauthenticate)/.test(req.url)
    )
      throw error;
    req.retried = true;
    await refreshSession();
    return api(req);
  },
);

export function errorText(error: unknown) {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail[0]?.msg || "Check your input.";
    return "Service unavailable. Please try again.";
  }
  return error instanceof Error ? error.message : "Please try again.";
}

type Upload = {
  file_id?: string;
  filename: string;
  status: string;
  error?: string;
};
export async function uploadFiles(
  files: File[],
  session: string,
  signal: AbortSignal,
  status: (message: string) => void,
) {
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  form.append("session_id", session);
  status("Uploading documents");
  const { data } = await api.post<{ files: Upload[] }>("/upload", form, {
    signal,
  });
  const bad = data.files.find(
    (file) => file.error || !file.file_id || file.status === "FAILED",
  );
  if (bad)
    throw new Error(
      bad.filename + " - " + (bad.error || "Upload failed. Try again."),
    );
  const ids = new Set(data.files.map((file) => file.file_id));
  for (let attempt = 0; attempt < 120; attempt++) {
    signal.throwIfAborted();
    const response = await api.get<{ documents: Upload[] }>(
      `/upload/status/session/${session}`,
      { signal },
    );
    const docs = response.data.documents.filter((doc) => ids.has(doc.file_id));
    const failed = docs.find((doc) => doc.status === "FAILED");
    if (failed)
      throw new Error(
        failed.filename + " could not be indexed. Check the file and retry.",
      );
    const done = docs.filter((doc) => doc.status === "COMPLETED").length;
    if (done === ids.size && done) return data.files[0].file_id;
    status(`Preparing documents · ${done} of ${ids.size} ready`);
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
  throw new Error(
    "Indexing is still in progress. Retry when the document is ready.",
  );
}

type StreamEvent = { type: "text" | "status" | "done" | "error"; text: string };
export async function streamChat(
  payload: object,
  signal: AbortSignal,
  receive: (event: StreamEvent) => void,
) {
  const send = () =>
    fetch(API + "/chat/stream", {
      method: "POST",
      credentials: "include",
      signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  let res = await send();
  if (res.status === 401) {
    await refreshSession();
    res = await send();
  }
  if (!res.ok || !res.body) {
    throw new Error(
      res.status === 403
        ? "You cannot access this conversation."
        : res.status === 429
          ? "Too many messages. Try again in a minute."
          : "Could not send this message. Reload the conversation and retry.",
    );
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) throw new Error("The response was interrupted. Please retry.");
      const lines = (buffer + value).split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        if (!line.trim()) continue;
        const event: StreamEvent = JSON.parse(line);
        if (event.type === "error") throw new Error(event.text);
        if (event.type === "done") return;
        receive(event);
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}
