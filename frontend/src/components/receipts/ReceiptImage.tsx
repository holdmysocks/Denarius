import { useReceiptImage } from "@/api/receipts";
import { cn } from "@/lib/utils";

/** A stored receipt image, loaded through the authenticated API client. */
export function ReceiptImage({ attachmentId, className }: { attachmentId: string; className?: string }) {
  const { data: src, isLoading, isError } = useReceiptImage(attachmentId);

  if (isLoading) {
    return (
      <div className={cn("flex items-center justify-center bg-muted/40 min-h-24", className)}>
        <div className="h-6 w-6 rounded-full border-2 border-primary border-t-transparent animate-spin" />
      </div>
    );
  }
  if (isError || !src) {
    return (
      <div className={cn("flex items-center justify-center bg-muted/40 min-h-24 px-3 text-center text-sm text-muted-foreground", className)}>
        The receipt image could not be loaded.
      </div>
    );
  }
  return <img src={src} alt="Receipt" className={cn("object-contain", className)} />;
}
