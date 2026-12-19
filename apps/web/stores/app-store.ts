"use client";
import { create } from "zustand";
import type { EngineStatus, Project } from "@/lib/types";
import { getProjects, getStatus, setEngineToken } from "@/lib/engine";

type AppState = { engineToken: string; engine: EngineStatus | null; projects: Project[]; refreshing: boolean; setToken: (token: string) => void; refresh: () => Promise<void> };
export const useAppStore = create<AppState>((set, get) => ({
  engineToken: "",
  engine: null,
  projects: [],
  refreshing: false,
  setToken: (token) => { setEngineToken(token); set({ engineToken: token }); },
  refresh: async () => {
    set({ refreshing: true });
    try { const [engine, projects] = await Promise.all([getStatus(), getProjects()]); set({ engine, projects: projects.items }); }
    finally { set({ refreshing: false }); }
  },
}));
