// The handbook section a citation points to, in a bottom sheet.
import { citationLabel } from "@shared/quick";
import { useEffect, useState } from "react";
import { ActivityIndicator } from "react-native";
import type { HandbookSection } from "@/lib/api";
import { useSession } from "@/lib/session";
import { Sheet, T } from "./ui";

export function CitationSheet({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { guard } = useSession();
  // The result is kept with the id it belongs to; a result for another id means "loading".
  const [loaded, setLoaded] = useState<{ id: string; section: HandbookSection | "error" } | null>(null);
  const section = id && loaded?.id === id ? loaded.section : "loading";

  useEffect(() => {
    if (!id) return;
    let live = true;
    guard((api) => api.handbook(id))
      .then((s) => live && setLoaded({ id, section: s ?? "error" }))
      .catch(() => live && setLoaded({ id, section: "error" }));
    return () => {
      live = false;
    };
  }, [id, guard]);

  const title = typeof section === "object" ? `Handbook: ${section.section}` : `Handbook: ${citationLabel(id ?? "")}`;
  return (
    <Sheet visible={!!id} onClose={onClose} title={title}>
      {section === "loading" && <ActivityIndicator />}
      {section === "error" && <T soft>This section isn&apos;t in the handbook any more.</T>}
      {typeof section === "object" && <T style={{ lineHeight: 24 }}>{section.text}</T>}
    </Sheet>
  );
}
