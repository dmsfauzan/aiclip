"use client";
import { create } from "zustand";
import type { EngineStatus, Project } from "@/lib/types";
import type { WsStatus } from "@/lib/ws";
import { getProjects, getStatus, setEngineToken } from "@/lib/engine";

export type JobEvent = { id: string; type: string; status: string; progress: number; message: string; result?: any; error?: { code: string; message: string } | null };

type AppState = {
  engineToken: string;
  engine: EngineStatus | null;
  projects: Project[];
  refreshing: boolean;
  wsStatus: WsStatus;
  prefs: Record<string, any>;
  jobEvents: Record<string, JobEvent>;
  jobTick: number;
  renderTick: number;
  theme: "dark" | "light";
  setTheme: (theme: "dark" | "light") => void;
  setToken: (token: string) => void;
  refresh: () => Promise<void>;
  setWsStatus: (status: WsStatus) => void;
  setPrefs: (prefs: Record<string, any>) => void;
  applyJobEvent: (job: JobEvent) => void;
};

export const useAppStore = create<AppState>((set, get) => ({
  engineToken: "",
  engine: null,
  projects: [],
  refreshing: false,
  wsStatus: "connecting",
  prefs: {},
  jobEvents: {},
  jobTick: 0,
  renderTick: 0,
  theme: "dark",
  setTheme: (theme) => {
    try { window.localStorage.setItem("clipforge:theme", theme); } catch { /* ignore */ }
    document.documentElement.classList.toggle("dark", theme === "dark");
    set({ theme });
  },
  setToken: (token) => { setEngineToken(token); set({ engineToken: token }); },
  refresh: async () => {
    set({ refreshing: true });
    try {
      const [engine, projects] = await Promise.all([getStatus(), getProjects()]);
      set({ engine, projects: projects.items });
    } finally {
      set({ refreshing: false });
    }
  },
  setWsStatus: (status) => set({ wsStatus: status }),
  setPrefs: (prefs) => set({ prefs }),
  applyJobEvent: (job) => set((state) => ({
    jobEvents: { ...state.jobEvents, [job.id]: job },
    jobTick: state.jobTick + 1,
    renderTick: job.type === "render" ? state.renderTick + 1 : state.renderTick,
  })),
}));
