import { useEffect, useRef, useState } from "react";
import { api, ApiError, Json, session } from "../api";
import { Modal, toast } from "./ui";

export type FileInfo = { id: number; name: string; type: string; size: number };
export const ACCEPT = ".jpg,.jpeg,.png,.webp,.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt";
const size = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

/** Phone photos are several MB; a page of homework is readable at 1800 px. Saves data and time on slow networks. */
async function shrink(f: File): Promise<File> {
  if (!/^image\/(jpeg|png|webp)$/.test(f.type) || f.size < 600_000) return f;
  try {
    const img = await createImageBitmap(f, { imageOrientation: "from-image" });
    const k = Math.min(1, 1800 / Math.max(img.width, img.height));
    const c = document.createElement("canvas");
    c.width = Math.round(img.width * k);
    c.height = Math.round(img.height * k);
    const g = c.getContext("2d")!;
    g.fillStyle = "#fff";
    g.fillRect(0, 0, c.width, c.height);
    g.drawImage(img, 0, 0, c.width, c.height);
    const blob = await new Promise<Blob | null>((ok) => c.toBlob(ok, "image/jpeg", 0.82));
    return blob && blob.size < f.size ? new File([blob], f.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" }) : f;
  } catch {
    return f; // not readable here: send it as it is and let the server decide
  }
}

/** Upload files to a path, with optional extra form fields. */
export async function upload<T = Json>(path: string, files: File[], fields: Record<string, string> = {}): Promise<T> {
  const form = new FormData();
  Object.entries(fields).forEach(([k, v]) => v && form.append(k, v));
  for (const f of files) form.append("files", await shrink(f));
  return api<T>(path, { form });
}

async function blobUrl(f: FileInfo): Promise<string> {
  const res = await fetch(`/api/lms/files/${f.id}`, { headers: { Authorization: `Bearer ${session.token}` } });
  if (!res.ok) throw new ApiError(res.status, "Could not open the file");
  return URL.createObjectURL(await res.blob());
}

/** Attached files. Photos open on the page; anything else is downloaded. */
export function Files({ files, onDelete }: { files?: FileInfo[]; onDelete?: (f: FileInfo) => void }) {
  const [photo, setPhoto] = useState<{ f: FileInfo; url: string } | null>(null);
  useEffect(() => () => { if (photo) URL.revokeObjectURL(photo.url); }, [photo]);
  if (!files?.length) return null;
  const open = async (f: FileInfo) => {
    try {
      const url = await blobUrl(f);
      if (f.type.startsWith("image/")) return setPhoto({ f, url });
      const a = document.createElement("a");
      a.href = url;
      a.download = f.name;
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  return (
    <div className="files">
      {files.map((f) => (
        <span key={f.id} className="file">
          <button type="button" onClick={(e) => { e.stopPropagation(); open(f); }}>{f.type.startsWith("image/") ? "🖼" : "📄"} {f.name} <span className="muted">{size(f.size)}</span></button>
          {onDelete && <button type="button" aria-label={`Remove ${f.name}`} onClick={() => onDelete(f)}>✕</button>}
        </span>
      ))}
      {photo && (
        <Modal wide title={photo.f.name} onClose={() => setPhoto(null)} footer={<a className="btn" href={photo.url} download={photo.f.name}>Download</a>}>
          <img src={photo.url} alt={photo.f.name} style={{ maxWidth: "100%", display: "block", margin: "0 auto" }} />
        </Modal>
      )}
    </div>
  );
}

/** Files chosen but not sent yet. */
export function PickFiles({ files, onChange, label = "Attach files" }: { files: File[]; onChange: (f: File[]) => void; label?: string }) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <div className="files">
      <button type="button" className="btn sm" onClick={() => ref.current?.click()}>📎 {label}</button>
      <input ref={ref} type="file" multiple hidden accept={ACCEPT} onChange={(e) => { onChange([...files, ...Array.from(e.target.files || [])].slice(0, 5)); e.target.value = ""; }} />
      {files.map((f, i) => <span key={i} className="file"><span>{f.name} <span className="muted">{size(f.size)}</span></span><button type="button" aria-label={`Remove ${f.name}`} onClick={() => onChange(files.filter((_, j) => j !== i))}>✕</button></span>)}
      {files.length === 0 && <span className="muted small">Photos, PDF, Word, Excel, PowerPoint or text; 5 files, 10 MB each</span>}
    </div>
  );
}

/** A button that sends the chosen files at once. */
export function UploadButton({ path, onDone, label }: { path: string; onDone: () => void; label: string }) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const send = async (list: File[]) => {
    if (!list.length) return;
    setBusy(true);
    try {
      await upload(path, list);
      onDone();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <button type="button" className="btn sm" disabled={busy} onClick={() => ref.current?.click()}>📎 {busy ? "Sending…" : label}</button>
      <input ref={ref} type="file" multiple hidden accept={ACCEPT} onChange={(e) => { send(Array.from(e.target.files || [])); e.target.value = ""; }} />
    </>
  );
}
