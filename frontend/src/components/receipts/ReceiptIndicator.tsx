import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Receipt } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { deleteReceipt } from "@/api/receipts";
import { ReceiptImage } from "./ReceiptImage";

/** Marks a transaction that has a receipt; click to view (and remove) it.
 * Renders nothing for a transaction without one. */
export function ReceiptIndicator({ attachmentIds }: { attachmentIds?: string[] }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!attachmentIds || attachmentIds.length === 0) return null;

  async function handleDelete() {
    if (!attachmentIds) return;
    setIsDeleting(true);
    setError(null);
    try {
      await Promise.all(attachmentIds.map((id) => deleteReceipt(id)));
      await queryClient.invalidateQueries({ queryKey: ["receipts", "lookup"] });
      setOpen(false);
    } catch (err) {
      const status = (err as { response?: { status?: number } }).response?.status;
      setError(
        status === 403
          ? "Only the person who added this receipt, or an admin, can remove it."
          : "Could not remove the receipt. Please try again.",
      );
    } finally {
      setIsDeleting(false);
      setConfirming(false);
    }
  }

  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="h-7 w-7 shrink-0 text-muted-foreground hover:text-foreground"
        onClick={() => setOpen(true)}
        aria-label="View receipt"
        title="View receipt"
      >
        <Receipt className="h-4 w-4" />
      </Button>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (!next) {
            setConfirming(false);
            setError(null);
          }
        }}
      >
        <DialogContent className="max-w-[95vw] sm:max-w-2xl max-h-[92svh] flex flex-col">
          <DialogHeader>
            <DialogTitle>Receipt</DialogTitle>
          </DialogHeader>
          <div className="overflow-auto min-h-0 space-y-3">
            {open && attachmentIds.map((id) => <ReceiptImage key={id} attachmentId={id} className="w-full" />)}
          </div>
          {error && (
            <div className="rounded-md bg-destructive/10 border border-destructive/30 text-destructive text-sm px-3 py-2">
              {error}
            </div>
          )}
          <DialogFooter className="gap-2 sm:gap-2">
            {confirming ? (
              <>
                <span className="text-sm text-muted-foreground sm:mr-auto self-center">
                  Remove this receipt? The transaction stays.
                </span>
                <Button type="button" variant="outline" onClick={() => setConfirming(false)} disabled={isDeleting}>
                  Keep
                </Button>
                <Button type="button" variant="destructive" onClick={handleDelete} disabled={isDeleting}>
                  {isDeleting ? "Removing…" : "Remove"}
                </Button>
              </>
            ) : (
              <>
                <Button type="button" variant="outline" className="sm:mr-auto" onClick={() => setConfirming(true)}>
                  Remove receipt
                </Button>
                <Button type="button" onClick={() => setOpen(false)}>
                  Close
                </Button>
              </>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
