import { create } from "zustand";
import type { ContentStatus, ImportProgress } from "@/api/types";

interface ContentState {
  status: ContentStatus | null;
  progress: ImportProgress | null;
  setStatus: (s: ContentStatus) => void;
  setProgress: (p: ImportProgress) => void;
}

export const useContent = create<ContentState>((set) => ({
  status: null,
  progress: null,
  setStatus: (status) => set({ status }),
  setProgress: (progress) =>
    set((s) => ({
      progress,
      status: s.status ? { ...s.status, importing: !progress.finished } : s.status,
    })),
}));

export function activeSnapshot(): string | null {
  return useContent.getState().status?.active?.id ?? null;
}
