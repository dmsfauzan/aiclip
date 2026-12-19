import { NextResponse } from "next/server";
import { readFile } from "node:fs/promises";
import path from "node:path";

export const dynamic = "force-dynamic";

function hostnameOf(hostHeader: string | null): string {
  const host = (hostHeader ?? "").trim().toLowerCase();
  if (host.startsWith("[")) return host.slice(1, host.indexOf("]"));
  return host.split(":")[0];
}

async function readEngineToken(): Promise<string> {
  if (process.env.ENGINE_TOKEN) return process.env.ENGINE_TOKEN.trim();
  const tokenFile = path.join(process.cwd(), "..", "..", "data", "engine-token.json");
  try {
    const parsed = JSON.parse(await readFile(tokenFile, "utf8")) as { token?: string };
    return parsed.token ?? "";
  } catch {
    return "";
  }
}

export async function GET(request: Request) {
  // Token hanya boleh diambil lewat host loopback (mitigasi DNS rebinding).
  const hostname = hostnameOf(request.headers.get("host"));
  if (!["localhost", "127.0.0.1", "::1"].includes(hostname)) {
    return NextResponse.json({ error: { code: "HOST_NOT_ALLOWED", message: "Hanya localhost." } }, { status: 403 });
  }
  const token = await readEngineToken();
  return NextResponse.json({
    engineUrl: process.env.NEXT_PUBLIC_ENGINE_URL || "http://127.0.0.1:8787",
    token,
  });
}
