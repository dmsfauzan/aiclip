"use client";
import { FormEvent, useState } from "react";
import { FolderKanban, Plus, Trash2 } from "lucide-react";
import { Badge, Button, Card, Input, SectionTitle } from "@/components/ui";
import { createProject } from "@/lib/engine";
import { useAppStore } from "@/stores/app-store";
import { formatDate } from "@/lib/utils";

export default function ProjectsPage() {
  const projects = useAppStore((s) => s.projects);
  const refresh = useAppStore((s) => s.refresh);
  const token = useAppStore((s) => s.engineToken);
  const engine = useAppStore((s) => s.engine);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      await createProject({ name, description });
      setName("");
      setDescription("");
      await refresh();
      setMessage("Project berhasil dibuat dan disimpan ke SQLite.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Gagal membuat project.");
    } finally {
      setBusy(false);
    }
  }

  async function onDelete(id: string, projectName: string) {
    if (!window.confirm(`Hapus project "${projectName}"? Semua metadata terkait akan dihapus.`)) return;
    try {
      const response = await fetch(`${process.env.NEXT_PUBLIC_ENGINE_URL || "http://127.0.0.1:8787"}/api/projects/${id}`, {
        method: "DELETE",
        headers: { "X-Engine-Token": token },
      });
      if (!response.ok) throw new Error("Gagal menghapus project.");
      await refresh();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Gagal menghapus project.");
    }
  }

  return (
    <>
      <SectionTitle eyebrow="Workspace" title="Projects" description="Kelola project klip video Anda. Semua metadata tersimpan lokal di SQLite." />
      <Card className="mb-6 p-5">
        <form onSubmit={onCreate} className="grid gap-3 md:grid-cols-[1fr_1.4fr_auto]">
          <Input placeholder="Nama project" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} disabled={!engine} />
          <Input placeholder="Deskripsi singkat (opsional)" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} disabled={!engine} />
          <Button type="submit" disabled={busy || !engine || !token}><Plus size={15} className="mr-2" />{busy ? "Menyimpan..." : "Buat Project"}</Button>
        </form>
        {!engine && <p className="mt-3 text-xs text-amber-300">Local Engine belum terhubung — tombol dinonaktifkan sampai engine aktif.</p>}
        {message && <p className="mt-3 text-xs text-muted-foreground">{message}</p>}
      </Card>
      {projects.length === 0 ? (
        <Card className="grid min-h-[260px] place-items-center border-dashed">
          <div className="text-center">
            <FolderKanban className="mx-auto mb-3 text-muted-foreground" />
            <p className="text-sm text-muted-foreground">Belum ada project.</p>
          </div>
        </Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {projects.map((project) => (
            <Card key={project.id} className="flex flex-col justify-between p-5">
              <div>
                <div className="mb-3 flex items-start justify-between gap-3">
                  <h2 className="font-medium">{project.name}</h2>
                  <Badge tone="success">{project.status}</Badge>
                </div>
                <p className="min-h-[40px] text-sm text-muted-foreground">{project.description || "Tanpa deskripsi."}</p>
              </div>
              <div className="mt-5 flex items-center justify-between border-t border-border pt-4 text-xs text-muted-foreground">
                <span>{project.video_count} video · {project.clip_count} clip</span>
                <span>{formatDate(project.updated_at)}</span>
                <button onClick={() => onDelete(project.id, project.name)} className="text-muted-foreground transition hover:text-red-300" aria-label="Hapus project">
                  <Trash2 size={15} />
                </button>
              </div>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}
