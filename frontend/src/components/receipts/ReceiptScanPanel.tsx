import { useState } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { confidenceLevel, type ConfidenceLevel, type ReceiptScan } from "@/api/receipts";
import { cn, formatCurrency, formatDate } from "@/lib/utils";
import { ReceiptImage } from "./ReceiptImage";

const LEVEL_LABEL: Record<ConfidenceLevel, string> = {
  high: "Confident",
  medium: "Check this",
  low: "Best guess",
  none: "Not found",
};

const LEVEL_CLASS: Record<ConfidenceLevel, string> = {
  high: "text-emerald-600",
  medium: "text-amber-600",
  low: "text-amber-600",
  none: "text-muted-foreground",
};

function ReadField({ label, value, confidence }: { label: string; value: string | null; confidence: number }) {
  const level = value === null ? "none" : confidenceLevel(confidence);
  return (
    <div className="flex items-baseline justify-between gap-2 text-sm">
      <span className="text-muted-foreground shrink-0">{label}</span>
      <span className="min-w-0 text-right">
        <span className="font-medium break-words">{value ?? "—"}</span>
        <span className={cn("block text-xs", LEVEL_CLASS[level])}>{LEVEL_LABEL[level]}</span>
      </span>
    </div>
  );
}

/** The scanned receipt beside the transaction form: the photo, what was read
 * from it and how sure the reader is, and the raw text on request. */
export function ReceiptScanPanel({ scan, onRemove, className }: { scan: ReceiptScan; onRemove: () => void; className?: string }) {
  const [zoomOpen, setZoomOpen] = useState(false);
  const { suggestion, attachment } = scan;
  const amount = suggestion.amount === null ? null : formatCurrency(suggestion.amount);

  return (
    <div className={cn("rounded-md border bg-muted/20 p-3 space-y-3", className)}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">Receipt</span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-muted-foreground hover:text-destructive"
          onClick={onRemove}
        >
          <X className="h-3.5 w-3.5 mr-1" />
          Remove
        </Button>
      </div>

      <div className="flex gap-3 sm:block sm:space-y-3">
        <button
          type="button"
          className="shrink-0 w-24 sm:w-full rounded border bg-background overflow-hidden focus:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          onClick={() => setZoomOpen(true)}
          aria-label="View receipt full size"
        >
          <ReceiptImage attachmentId={attachment.id} className="w-full h-32 sm:h-56" />
        </button>

        <div className="flex-1 min-w-0 space-y-1.5">
          {suggestion.ocr_available ? (
            <>
              <ReadField label="Total" value={amount} confidence={suggestion.amount_confidence} />
              <ReadField
                label="Date"
                value={suggestion.date ? formatDate(suggestion.date) : null}
                confidence={suggestion.date_confidence}
              />
              <ReadField label="Merchant" value={suggestion.merchant} confidence={suggestion.merchant_confidence} />
            </>
          ) : (
            <p className="text-sm text-muted-foreground">
              The photo was saved, but its text could not be read. Fill in the details by hand.
            </p>
          )}
        </div>
      </div>

      {suggestion.raw_text && (
        <details className="text-xs">
          <summary className="cursor-pointer text-muted-foreground select-none">Text read from the receipt</summary>
          <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded bg-background border p-2 font-mono">
            {suggestion.raw_text}
          </pre>
        </details>
      )}

      <Dialog open={zoomOpen} onOpenChange={setZoomOpen}>
        <DialogContent className="max-w-[95vw] sm:max-w-2xl max-h-[92svh] flex flex-col">
          <DialogHeader>
            <DialogTitle>Receipt</DialogTitle>
          </DialogHeader>
          <div className="overflow-auto min-h-0">
            <ReceiptImage attachmentId={attachment.id} className="w-full" />
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
