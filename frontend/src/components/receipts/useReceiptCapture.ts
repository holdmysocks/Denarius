import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  attachReceipt,
  deleteReceipt,
  receiptErrorMessage,
  scanReceipt,
  type ReceiptScan,
} from "@/api/receipts";

/** State for one receipt between the scan and saving its transaction. */
export function useReceiptCapture() {
  const queryClient = useQueryClient();
  const [scan, setScan] = useState<ReceiptScan | null>(null);
  const [isScanning, setIsScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function removePending(attachmentId: string) {
    // Best effort: the server also clears scans left unattached for a day.
    deleteReceipt(attachmentId).catch(() => undefined);
  }

  /** Upload a photo and read it. Resolves to null (with `error` set) on failure. */
  async function scanFile(file: File): Promise<ReceiptScan | null> {
    setError(null);
    setIsScanning(true);
    try {
      const result = await scanReceipt(file);
      if (scan) removePending(scan.attachment.id);
      setScan(result);
      return result;
    } catch (err) {
      setError(receiptErrorMessage(err, "Could not scan the receipt. Please try again."));
      return null;
    } finally {
      setIsScanning(false);
    }
  }

  /** Attach the scanned receipt to the transaction that was just saved.
   * Never throws: the transaction already exists, so a failure here must not
   * look like a failed save. */
  async function attachTo(transactionId: string): Promise<void> {
    if (!scan) return;
    const attachmentId = scan.attachment.id;
    setScan(null);
    try {
      await attachReceipt(attachmentId, transactionId);
      queryClient.invalidateQueries({ queryKey: ["receipts", "lookup"] });
    } catch {
      setError("The transaction was saved, but the receipt could not be attached to it.");
    }
  }

  /** Drop the scanned receipt (form cancelled, or removed by the user). */
  function discard() {
    if (scan) removePending(scan.attachment.id);
    setScan(null);
  }

  return { scan, isScanning, error, clearError: () => setError(null), scanFile, attachTo, discard };
}

export type ReceiptCapture = ReturnType<typeof useReceiptCapture>;
