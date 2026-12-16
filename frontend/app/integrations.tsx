"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorText } from "./client";

type Tool = { name: string; description?: string | null };
type Server = { id: string; name: string; enabled: boolean; transport: string };
type TestResult = { reachable: boolean; tools: Tool[]; error?: string };
type GmailStatus = { connected: boolean; email: string | null; configured: boolean };

export default function MCPSettingsModal({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [servers, setServers] = useState<Server[]>([]);
  const [toolsByServer, setToolsByServer] = useState<Record<string, Tool[]>>({});
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [gmail, setGmail] = useState<GmailStatus>({ connected: false, email: null, configured: false });
  const load = useCallback(async () => {
    const res = await api.get<Server[]>("/mcp/servers");
    setServers(res.data);
  }, []);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    api.get<Server[]>("/mcp/servers").then(({ data }) => setServers(data)).catch((e) => setNotice(errorText(e)));
    api.get<GmailStatus>("/mcp/gmail/status").then(({ data }) => setGmail(data)).catch(() => {});
    return () => el.close();
  }, []);
  async function run(task: () => Promise<string>) {
    setBusy(true);
    try {
      setNotice(await task());
      await load();
    } catch (error) {
      setNotice(errorText(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <dialog ref={dialog} aria-label="MCP servers" onCancel={onClose} className="m-auto w-[94%] max-w-2xl rounded-3xl p-6 text-sm text-stone-800 shadow-2xl backdrop:bg-stone-950/45 sm:p-8">
      <div className="flex items-start justify-between gap-4">
        <div><h2 className="text-xl font-semibold tracking-tight">Connect tools</h2><p className="mt-1 text-xs text-stone-500">Add an MCP compatible service to Aroma</p></div>
        <button aria-label="Close integrations" className="rounded-xl px-3 py-2 hover:bg-stone-100" onClick={onClose}>Close</button>
      </div>
      <p className="my-4 leading-relaxed text-stone-600">Add a public HTTPS MCP endpoint. Aroma discovers its tools, which can receive relevant conversation context when enabled. Check each provider before use. Private network addresses are blocked.</p>
      <section className="mb-5 flex flex-wrap items-center gap-3 rounded-2xl border border-stone-200 p-4">
        <div className="mr-auto"><strong>Gmail</strong><p className="mt-1 text-xs text-stone-500">Search and read messages using Google sign-in. Aroma requests read-only Gmail access.</p>{gmail.connected && <p className="mt-1 text-xs text-emerald-800">Connected as {gmail.email}</p>}</div>
        {gmail.connected ? <button disabled={busy} className="rounded-xl border px-3 py-2 hover:bg-stone-50" onClick={() => run(async () => { await api.delete("/mcp/gmail/disconnect"); setGmail({ ...gmail, connected: false, email: null }); return "Gmail disconnected"; })}>Disconnect</button> : <button disabled={!gmail.configured || busy} className="rounded-xl bg-stone-900 px-4 py-2.5 text-white disabled:opacity-40" title={!gmail.configured ? "Google OAuth credentials are not configured" : "Continue to Google"} onClick={async () => { try { const { data } = await api.get<{authorization_url:string}>("/mcp/gmail/connect"); window.location.assign(data.authorization_url); } catch (e) { setNotice(errorText(e)); } }}>Continue with Google</button>}
      </section>
      <form className="mt-5 grid gap-4 rounded-2xl border border-stone-200 bg-stone-50 p-4 sm:grid-cols-2 sm:items-end" onSubmit={(event) => {
        event.preventDefault();
        const form = event.currentTarget;
        run(async () => {
          await api.post("/mcp/servers", Object.fromEntries(new FormData(form)));
          form.reset();
          return "Server added. Test it, then enable it when ready.";
        });
      }}>
        <label className="text-xs font-medium text-stone-600">Server name<input required maxLength={100} name="name" placeholder="My tools" className="mt-1 block w-full rounded-xl border border-stone-200 bg-white p-3 outline-none focus:border-emerald-700" /></label>
        <label className="text-xs font-medium text-stone-600">Server URL<input required type="url" name="url" placeholder="https://provider.example/mcp" className="mt-1 block w-full rounded-xl border border-stone-200 bg-white p-3 outline-none focus:border-emerald-700" /></label>
        <label className="text-xs font-medium text-stone-600 sm:col-span-2">Bearer token <span className="font-normal text-stone-400">(optional)</span><input type="password" autoComplete="off" name="auth_token" placeholder="Paste a provider token" className="mt-1 block w-full rounded-xl border border-stone-200 bg-white p-3 outline-none focus:border-emerald-700" /><span className="mt-1 block font-normal text-stone-400">Encrypted before storage. OAuth sign in is not supported yet.</span></label>
        <button className="rounded-xl bg-stone-900 px-4 py-3 font-medium text-white hover:bg-stone-700 disabled:opacity-50 sm:col-span-2" disabled={busy}>Connect server</button>
      </form>
      <p role="status" className="min-h-10 py-3 text-stone-600">{notice}</p>
      <div className="max-h-[45vh] space-y-3 overflow-y-auto">
        {servers.map((server) => {
          const path = "/mcp/servers/" + server.id;
          return <article key={server.id} className="rounded-2xl border border-stone-200 p-4">
            <div className="flex flex-wrap items-center gap-2">
              <div className="mr-auto min-w-32"><strong className="break-all">{server.name}</strong><p className="mt-1 text-xs text-stone-500">{server.enabled ? "Enabled for chat" : "Not enabled"}</p></div>
              <button className="rounded-lg px-3 py-2 hover:bg-stone-100 disabled:opacity-50" disabled={busy} onClick={() => run(async () => {
                const { data } = await api.post<TestResult>(path + "/test");
                if (data.reachable) setToolsByServer((old) => ({ ...old, [server.id]: data.tools }));
                return data.reachable ? `${data.tools.length} tools found` : data.error || "Could not connect";
              })}>Test</button>
              <button className="rounded-lg px-3 py-2 hover:bg-stone-100 disabled:opacity-50" disabled={busy} onClick={() => run(async () => {
                await api.post(path + (server.enabled ? "/disable" : "/enable"));
                return server.enabled ? "Server disabled" : "Server enabled for chat";
              })}>{server.enabled ? "Disable" : "Enable"}</button>
              <button className="rounded-lg px-3 py-2 text-red-700 hover:bg-red-50 disabled:opacity-50" disabled={busy} onClick={() => {
                if (confirm("Remove this MCP server?")) run(async () => { await api.delete(path); setToolsByServer((old) => { const next = { ...old }; delete next[server.id]; return next; }); return "Server removed"; });
              }}>Remove</button>
            </div>
            {toolsByServer[server.id]?.length ? <div className="mt-4 border-t border-stone-100 pt-3"><p className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">Available tools</p><div className="flex flex-wrap gap-2">{toolsByServer[server.id].map((tool) => <span key={tool.name} title={tool.description || undefined} className="rounded-lg bg-stone-100 px-2.5 py-1.5 text-xs text-stone-700">{tool.name}</span>)}</div></div> : null}
          </article>;
        })}
      </div>
    </dialog>
  );
}
