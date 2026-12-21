export type WsStatus = "connecting" | "connected" | "reconnecting" | "offline";
export type EngineEvent = { type: string; payload: any; ts?: string };

/** Koneksi WebSocket ke Local Engine dengan reconnect backoff (1 → 15 dtk). */
export function connectEngineSocket(options: { engineUrl: string; token: string; onEvent: (event: EngineEvent) => void; onStatus: (status: WsStatus) => void }): () => void {
  let socket: WebSocket | null = null;
  let disposed = false;
  let attempt = 0;
  let timer: number | undefined;
  const url = `${options.engineUrl.replace(/^http/, "ws")}/api/ws?token=${encodeURIComponent(options.token)}`;

  const schedule = () => {
    if (disposed) return;
    attempt += 1;
    const delay = Math.min(15000, 1000 * 2 ** Math.min(attempt - 1, 4));
    timer = window.setTimeout(open, delay);
  };

  const open = () => {
    if (disposed) return;
    options.onStatus(attempt === 0 ? "connecting" : "reconnecting");
    try { socket = new WebSocket(url); } catch { schedule(); return; }
    socket.onopen = () => { attempt = 0; options.onStatus("connected"); };
    socket.onmessage = (event) => {
      try {
        const data = JSON.parse(String(event.data)) as EngineEvent;
        if (data && typeof data.type === "string" && !["connected", "ping"].includes(data.type)) options.onEvent(data);
      } catch { /* abaikan pesan tidak valid */ }
    };
    socket.onclose = () => {
      socket = null;
      if (disposed) return;
      options.onStatus("offline");
      schedule();
    };
    socket.onerror = () => { try { socket?.close(); } catch { /* abaikan */ } };
  };

  open();
  return () => {
    disposed = true;
    if (timer) window.clearTimeout(timer);
    try { socket?.close(); } catch { /* abaikan */ }
  };
}
